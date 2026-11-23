"""Raw captures (data/snapshots) -> validated snapshots. Never contacts IG."""

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import timezone
from decimal import Decimal

from investment_buddy import captures
from investment_buddy.models import Asset, AssetsPage, InstrumentDetails

_ASSETS = re.compile(r"^/eu-investments-api-gateway/accounts/[^/]+/assets$")
_DETAILS = re.compile(r"^/eu-investments-api-gateway/instruments/[^/]+/details$")


@dataclass
class Snapshot:
    captured_at_utc: str
    positions: list[Asset]
    summary: dict[str, Decimal]
    sources: list[dict]  # [{file, sha256}]
    digest: str = ""


@dataclass
class Parsed:
    snapshots: list[Snapshot] = field(default_factory=list)
    details: list[InstrumentDetails] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def _load(day: str, entry: dict, problems: list[str], model):
    """Read one capture, check its hash against the index, validate it. None (and a problem) on failure."""
    path = captures.SNAPSHOTS_DIR / day / entry["file"]
    try:
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != entry["sha256"]:
            raise ValueError("file does not match the hash recorded at capture time")
        return model.model_validate(json.loads(raw, parse_float=Decimal))
    except (OSError, ValueError) as e:  # pydantic's ValidationError and JSONDecodeError are ValueErrors
        problems.append(f"{entry['file']}: {str(e).splitlines()[0]}")
        return None


def parse_captures() -> Parsed:
    out = Parsed()
    pages = []  # (captured_at_utc, file, sha256, AssetsPage), in capture order
    for day in sorted(captures.list_days()):
        for e in captures.read_index(day):
            if not e["file"] or e["host"] != "api.ig.com" or e["status"] != 200:
                continue
            if _ASSETS.match(e["path"]):
                page = _load(day, e, out.problems, AssetsPage)
                if page:
                    pages.append((e["captured_at_utc"], e["file"], e["sha256"], page))
            elif _DETAILS.match(e["path"]):
                details = _load(day, e, out.problems, InstrumentDetails)
                if details:
                    out.details.append(details)

    group: list = []
    for item in pages:
        number = item[3].meta.pageNumber
        if number == 0:
            if group:
                out.problems.append(f"incomplete page set starting {group[0][0]}: dropped")
            group = [item]
        elif group and number == len(group):
            group.append(item)
        else:
            out.problems.append(f"{item[1]}: page {number} without its predecessors, dropped")
            continue
        if len(group) == group[0][3].meta.totalPages:
            _close(group, out)
            group = []
    if group:
        out.problems.append(f"incomplete page set starting {group[0][0]}: dropped")
    return out


def _close(group: list, out: Parsed) -> None:
    positions = [a for _, _, _, page in group for a in page.assets]
    first = group[0][3]
    problems = []
    if len(positions) != first.meta.totalResults:
        problems.append(f"{len(positions)} positions, expected {first.meta.totalResults}")
    if abs(sum(a.currentValue.amount for a in positions) - first.summary.currentValue.amount) > Decimal("0.01"):
        problems.append("sum of position values differs from the summary")
    if problems:
        out.problems.append(f"page set starting {group[0][0]}: {'; '.join(problems)}: dropped")
        return
    sources = [{"file": f, "sha256": h} for _, f, h, _ in group]
    out.snapshots.append(
        Snapshot(
            captured_at_utc=group[0][0],
            positions=positions,
            summary={
                "positions_value": first.summary.currentValue.amount,
                "total_pnl_amount": first.summary.totalProfitAndLossAmount.amount,
                "total_pnl_ratio": first.summary.totalProfitAndLossRatio,
            },
            sources=sources,
            digest=hashlib.sha256("".join(s["sha256"] for s in sources).encode()).hexdigest(),
        )
    )


def to_utc_text(dt) -> str:
    return dt.astimezone(timezone.utc).isoformat()
