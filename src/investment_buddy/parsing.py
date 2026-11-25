"""Raw captures (data/snapshots) -> validated snapshots. Never contacts IG."""

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

from pydantic import ValidationError

from investment_buddy import captures, config
from investment_buddy.models import (
    Asset, AssetsPage, InstrumentDetails, Order, OrdersPage, Transaction, TransactionsPage, ValueHistory)

_cfg = config.get()
API_HOST = _cfg.ig.api_host
_ASSETS = re.compile(_cfg.ig.endpoints.assets)
_DETAILS = re.compile(_cfg.ig.endpoints.instrument_details)
_HISTORY = re.compile(_cfg.ig.endpoints.value_history)
_TRANSACTIONS = re.compile(_cfg.ig.endpoints.transactions)
_ORDERS = re.compile(_cfg.ig.endpoints.orders_history)
PAIRING_WINDOW = timedelta(seconds=_cfg.parsing.history_pairing_window_seconds)
# A missing or duplicated position is caught by the count and identifier checks, not by this value check.
VALUE_TOLERANCE = _cfg.parsing.value_tolerance


class Problem(str):
    """A problem message that remembers when the capture it is about was taken (`at`, UTC ISO text)."""

    def __new__(cls, text: str, at: str):
        obj = super().__new__(cls, text)
        obj.at = at
        return obj


@dataclass
class Snapshot:
    captured_at_utc: str
    positions: list[Asset]
    summary: dict[str, Decimal]
    sources: list[dict]  # [{role, file, sha256}]
    digest: str = ""  # of the positions pages (names and hashes) only, so that a later pairing does not change it
    total_value: Decimal | None = None  # last point of the paired value history
    total_value_date: str | None = None


@dataclass
class LedgerRow:
    tx: Transaction
    source_file: str
    source_sha256: str


@dataclass
class OrderRow:
    order: Order
    source_file: str
    source_sha256: str


@dataclass
class Parsed:
    snapshots: list[Snapshot] = field(default_factory=list)
    details: list[InstrumentDetails] = field(default_factory=list)
    ledger: list[LedgerRow] = field(default_factory=list)  # one row per referenceId
    orders: list[OrderRow] = field(default_factory=list)  # one row per orderId, any page of any capture
    ledger_captures: list[dict] = field(default_factory=list)  # one per transactions capture: window and size
    history_points: list[dict] = field(default_factory=list)  # every point of every value-history capture
    problems: list[str] = field(default_factory=list)


def _is_hourly(day: str, entry: dict) -> bool:
    """A value history whose points are epoch timestamps (hourly), not dates: not a daily value, not an error."""
    try:
        points = json.loads((captures.SNAPSHOTS_DIR / day / entry["file"]).read_bytes()).get("totalValueSnapshots") or []
    except (OSError, ValueError, AttributeError):
        return False  # unreadable: the normal loading reports it
    return bool(points) and all(isinstance(p.get("pointInTime"), (int, float)) for p in points[:3] if isinstance(p, dict))


def _load(day: str, entry: dict, problems: list[str], model):
    """Read one capture, check its hash against the index, validate it. None (and a problem) on failure."""
    path = captures.SNAPSHOTS_DIR / day / entry["file"]
    try:
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != entry["sha256"]:
            raise ValueError("file does not match the hash recorded at capture time")
        return model.model_validate(json.loads(raw, parse_float=Decimal))
    except ValidationError as e:
        first = e.errors()[0]
        where = ".".join(str(p) for p in first["loc"])
        problems.append(Problem(f"{entry['file']}: {where + ': ' if where else ''}{first['msg']}", entry["captured_at_utc"]))
        return None
    except (OSError, ValueError) as e:  # includes JSONDecodeError
        problems.append(Problem(f"{entry['file']}: {str(e).splitlines()[0]}", entry["captured_at_utc"]))
        return None


def parse_captures() -> Parsed:
    out = Parsed()
    pages = []  # (captured_at_utc, file, sha256, AssetsPage), in capture order
    histories = []  # (captured_at, file, sha256, ValueHistory)
    ledger_by_ref: dict[str, LedgerRow] = {}
    orders_by_id: dict[str, OrderRow] = {}
    for day in sorted(captures.list_days()):
        for e in captures.read_index(day):
            if not e["file"] or e["host"] != API_HOST or e["status"] != 200:
                continue
            if _ASSETS.match(e["path"]):
                page = _load(day, e, out.problems, AssetsPage)
                if page:
                    pages.append((e["captured_at_utc"], e["file"], e["sha256"], page))
            elif _DETAILS.match(e["path"]):
                details = _load(day, e, out.problems, InstrumentDetails)
                if details:
                    out.details.append(details)
            elif _HISTORY.match(e["path"]):
                time_range = parse_qs(urlsplit(e.get("url", "")).query).get("timeRange", [None])[0]
                if time_range is not None and time_range not in _cfg.ig.value_history.stored_ranges:
                    continue  # ONE_DAY / ONE_WEEK: hourly epoch timestamps, not handled (and not an error)
                if _is_hourly(day, e):
                    continue  # observed 2026-11-25: IG also answered ONE_MONTH with hourly points, so the format decides, not the range name
                history = _load(day, e, out.problems, ValueHistory)
                if history and history.totalValueSnapshots:
                    histories.append((datetime.fromisoformat(e["captured_at_utc"]), e["file"], e["sha256"], history))
                    out.history_points += [
                        {"point_date": pt.pointInTime.isoformat(), "value": pt.value, "captured_at_utc": e["captured_at_utc"],
                         "source_file": e["file"], "source_sha256": e["sha256"]} for pt in history.totalValueSnapshots]
            elif _ORDERS.match(e["path"]):
                orders_page = _load(day, e, out.problems, OrdersPage)
                for o in orders_page.orders if orders_page else []:
                    known = orders_by_id.get(o.orderId)
                    if known is None:
                        orders_by_id[o.orderId] = row = OrderRow(o, e["file"], e["sha256"])
                        out.orders.append(row)
                    elif known.order != o:
                        out.problems.append(Problem(
                            f"{e['file']}: order {o.orderId} differs from the same order in {known.source_file}", e["captured_at_utc"]))
            elif _TRANSACTIONS.match(e["path"]):
                ledger_page = _load(day, e, out.problems, TransactionsPage)
                query = parse_qs(urlsplit(e.get("url", "")).query)
                if ledger_page and ("startDate" not in query or "endDate" not in query):
                    out.problems.append(Problem(f"{e['file']}: query without startDate/endDate, the covered period is unknown",
                                                e["captured_at_utc"]))
                elif ledger_page:
                    out.ledger_captures.append({
                        "captured_at_utc": e["captured_at_utc"], "window_start": query["startDate"][0][:10],
                        "window_end": query["endDate"][0][:10], "entry_count": len(ledger_page.transactions),
                        "source_file": e["file"], "source_sha256": e["sha256"]})
                    for t in ledger_page.transactions:
                        known = ledger_by_ref.get(t.referenceId)
                        if known is None:
                            ledger_by_ref[t.referenceId] = row = LedgerRow(t, e["file"], e["sha256"])
                            out.ledger.append(row)
                        elif known.tx != t:
                            out.problems.append(Problem(
                                f"{e['file']}: entry {t.referenceId} differs from the same entry in {known.source_file}",
                                e["captured_at_utc"]))

    group: list = []
    for item in pages:
        number = item[3].meta.pageNumber
        if number == 0:
            if group:
                out.problems.append(Problem(f"incomplete page set starting {group[0][0]}: dropped", group[0][0]))
            group = [item]
        elif group and number == len(group):
            group.append(item)
        else:
            out.problems.append(Problem(f"{item[1]}: page {number} without its predecessors, dropped", item[0]))
            continue
        if len(group) == group[0][3].meta.totalPages:
            _close(group, out, histories)
            group = []
    if group:
        out.problems.append(Problem(f"incomplete page set starting {group[0][0]}: dropped", group[0][0]))
    return out


def _close(group: list, out: Parsed, histories: list) -> None:
    positions = [a for _, _, _, page in group for a in page.assets]
    first = group[0][3]
    problems = []
    ids = [a.instrument.instrumentData.id for a in positions]
    if len(positions) != first.meta.totalResults:
        problems.append(f"{len(positions)} positions, expected {first.meta.totalResults}")
    if len(set(ids)) != len(ids):
        problems.append("a position appears on two pages (the list changed between the page requests)")
    summary_value = first.summary.currentValue.amount
    drift = abs(sum(a.currentValue.amount for a in positions) - summary_value)
    if drift > VALUE_TOLERANCE * summary_value:
        bps = drift / summary_value * 10000 if summary_value else drift
        problems.append(f"sum of position values differs from the summary by {bps:.1f} bps")
    if problems:
        out.problems.append(Problem(f"page set starting {group[0][0]}: {'; '.join(problems)}: dropped", group[0][0]))
        return
    sources = [{"role": "assets_page", "file": f, "sha256": h} for _, f, h, _ in group]
    snapshot = Snapshot(
        captured_at_utc=group[0][0],
        positions=positions,
        summary={
            "positions_value": first.summary.currentValue.amount,
            "total_pnl_amount": first.summary.totalProfitAndLossAmount.amount,
            "total_pnl_ratio": first.summary.totalProfitAndLossRatio,
        },
        sources=sources,
        # file names carry the capture time: identical payloads captured at different times are distinct snapshots
        digest=hashlib.sha256("".join(f"{s['file']}:{s['sha256']}" for s in sources).encode()).hexdigest(),
    )
    at = datetime.fromisoformat(group[0][0])
    nearest = min(histories, key=lambda h: abs(h[0] - at), default=None)
    if nearest and abs(nearest[0] - at) <= PAIRING_WINDOW:
        last = max(nearest[3].totalValueSnapshots, key=lambda p: p.pointInTime)
        snapshot.total_value, snapshot.total_value_date = last.value, last.pointInTime.isoformat()
        snapshot.sources.append({"role": "value_history", "file": nearest[1], "sha256": nearest[2]})
    out.snapshots.append(snapshot)


def to_utc_text(dt) -> str:
    return dt.astimezone(timezone.utc).isoformat()
