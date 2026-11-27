"""The decisions the owner carried out, linked to the IG orders that carried them out (phase 3, docs/decisions.md 2026-11-27).

A decision answered "Done" opens an `execution`: the instrument, the side and the amount Python suggested. It stays open until the owner closes
it, so that it can be carried out in several orders over several days. Python only PROPOSES which stored order belongs to which execution
(same instrument, same side, placed after the decision); the owner confirms, and an order may be split between several executions or belong to
none ("my own initiative"). An order created before `order_links.legacy_before` is history and is never asked about."""

import sqlite3
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from investment_buddy import config

ZERO = Decimal(0)
SIDE = {"buy": "BUY", "sell": "SELL"}  # the kind of an order of sizing.suggest -> the side of an IG order
NONE = "none"  # the owner's own initiative: no decision behind the order


def open_execution(conn: sqlite3.Connection, kind: str, decision_id: int, ref: str, name: str, order: dict | None) -> int | None:
    """Follow a decision the owner carried out. No order suggested (HOLD, below the minimum...) means nothing to follow. Call inside a transaction."""
    if not order or order.get("kind") not in SIDE or order.get("amount") is None:
        return None
    return conn.execute("INSERT INTO execution (decision_kind, decision_id, ref, name, direction, suggested_amount, opened_at_utc) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (kind, decision_id, ref, name, SIDE[order["kind"]], str(order["amount"]), datetime.now(timezone.utc).isoformat())).lastrowid


def forget(conn: sqlite3.Connection, kind: str, decision_ids: list[int]) -> None:
    """Remove the executions of decisions that are being deleted, with their links and closings. Call inside a transaction."""
    for i in decision_ids:
        ids = [r[0] for r in conn.execute("SELECT execution_id FROM execution WHERE decision_kind = ? AND decision_id = ?", (kind, i))]
        for e in ids:
            conn.execute("DELETE FROM order_link WHERE execution_id = ?", (e,))
            conn.execute("DELETE FROM execution_close WHERE execution_id = ?", (e,))
            conn.execute("DELETE FROM execution WHERE execution_id = ?", (e,))


def _amount(order: sqlite3.Row) -> Decimal:
    return abs(Decimal(order["cash_amount"]))  # the sign of the amount does not matter: the side says it


def _allocated(conn: sqlite3.Connection) -> tuple[dict[str, Decimal], dict[int, Decimal]]:
    """What the links have taken of each order and given to each execution."""
    by_order: dict[str, Decimal] = {}
    by_exec: dict[int, Decimal] = {}
    for r in conn.execute("SELECT order_id, execution_id, amount FROM order_link"):
        a = Decimal(r["amount"])
        by_order[r["order_id"]] = by_order.get(r["order_id"], ZERO) + a
        if r["execution_id"] is not None:
            by_exec[r["execution_id"]] = by_exec.get(r["execution_id"], ZERO) + a
    return by_order, by_exec


def _executions(conn: sqlite3.Connection, where: str = "", args: tuple = ()) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT e.*, c.reason, c.note AS close_note, c.closed_at_utc FROM execution e LEFT JOIN execution_close c USING (execution_id) "
                                          + where + " ORDER BY e.opened_at_utc DESC, e.execution_id DESC", args)]


def proposals(conn: sqlite3.Connection) -> dict:
    """The orders still to be linked, newest first: {rows, legacy}. A row: order_id, when, name, side, size, amount, remaining, options (the open
    executions of the same side opened before the order, the ones of the same instrument first and marked `match`) and `proposed` (the most recent
    match, or None). `legacy` counts the orders before the cut-off day, which are never asked about."""
    cutoff = config.get().order_links.legacy_before.isoformat()
    by_order, by_exec = _allocated(conn)
    open_ex = [e for e in _executions(conn) if e["reason"] is None]
    rows, legacy = [], 0
    for o in conn.execute("SELECT o.order_id, o.created_at_utc, o.instrument_name, o.direction, o.size, o.cash_amount, i.isin, i.ticker_code "
                          "FROM executed_order o LEFT JOIN instrument i USING (instrument_id) ORDER BY o.created_at_utc DESC, o.order_id"):
        remaining = _amount(o) - by_order.get(o["order_id"], ZERO)
        if o["created_at_utc"][:10] < cutoff:
            legacy += 1
            continue
        if remaining <= 0:
            continue
        options = [{"execution_id": e["execution_id"], "name": e["name"], "decided": e["opened_at_utc"][:10], "suggested": Decimal(e["suggested_amount"]),
                    "executed": by_exec.get(e["execution_id"], ZERO), "match": e["ref"] in (o["isin"], o["ticker_code"])}
                   for e in open_ex if e["direction"] == o["direction"] and e["opened_at_utc"][:19] <= o["created_at_utc"][:19]]
        options.sort(key=lambda x: not x["match"])  # stable: the most recent decision stays first among the matches
        rows.append({"order_id": o["order_id"], "when": o["created_at_utc"][:16].replace("T", " "), "name": o["instrument_name"], "side": o["direction"],
                     "size": o["size"], "amount": _amount(o), "remaining": remaining, "options": options,
                     "proposed": options[0]["execution_id"] if options and options[0]["match"] else None})
    return {"rows": rows, "legacy": legacy}


def stale(conn: sqlite3.Connection) -> list[dict]:
    """The decisions still followed after `open_alert_days`, oldest first: name, side, age_days, and the pack they came from."""
    limit, now = config.get().order_links.open_alert_days, datetime.now(timezone.utc)
    out = []
    for e in reversed(_executions(conn)):
        age = (now - datetime.fromisoformat(e["opened_at_utc"])).days
        if e["reason"] is not None or age <= limit:
            continue
        sql = ("SELECT r.pack_id FROM decision d JOIN research_response r USING (answer_id) WHERE d.decision_id = ?" if e["decision_kind"] == "answer"
               else "SELECT pack_id FROM consensus_decision WHERE decision_id = ?")
        pack = conn.execute(sql, (e["decision_id"],)).fetchone()
        out.append({"name": e["name"], "side": e["direction"], "age_days": age, "pack_id": pack[0] if pack else None})
    return out


def progress(conn: sqlite3.Connection, kind: str, decision_id: int) -> dict | None:
    """What became of a decision: suggested and executed amounts, the linked orders, the closing, and the flags (over the suggested amount, followed
    for too long, orders waiting to be linked). None if the decision opened no execution."""
    ex = next(iter(_executions(conn, "WHERE e.decision_kind = ? AND e.decision_id = ?", (kind, decision_id))), None)
    if ex is None:
        return None
    cfg = config.get().order_links
    orders = [{"link_id": r["link_id"], "when": r["created_at_utc"][:16].replace("T", " "), "amount": Decimal(r["amount"])} for r in conn.execute(
        "SELECT l.link_id, l.amount, o.created_at_utc FROM order_link l JOIN executed_order o USING (order_id) WHERE l.execution_id = ? "
        "ORDER BY o.created_at_utc", (ex["execution_id"],))]
    executed, suggested = sum((o["amount"] for o in orders), ZERO), Decimal(ex["suggested_amount"])
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(ex["opened_at_utc"])).days
    waiting = sum(any(o["execution_id"] == ex["execution_id"] for o in r["options"] if o["match"]) for r in proposals(conn)["rows"])
    return {"execution_id": ex["execution_id"], "name": ex["name"], "side": ex["direction"], "suggested": suggested, "executed": executed,
            "left": max(suggested - executed, ZERO), "orders": orders, "over": executed > suggested * (1 + cfg.over_tolerance_pct / 100),
            "closed": {"reason": ex["reason"], "note": ex["close_note"], "date": ex["closed_at_utc"][:10]} if ex["reason"] else None,
            "age_days": age, "stale": ex["reason"] is None and age > cfg.open_alert_days, "waiting": waiting}


def link(conn: sqlite3.Connection, order_id: str, parts: dict[int | None, Decimal]) -> None:
    """Give parts of an order to executions (key None: no decision). The parts are positive and fit in what is left of the order. Call inside a
    transaction."""
    order = conn.execute("SELECT cash_amount FROM executed_order WHERE order_id = ?", (order_id,)).fetchone()
    if order is None:
        raise ValueError("this order is not stored")
    left = _amount(order) - _allocated(conn)[0].get(order_id, ZERO)
    if not parts or any(a <= 0 for a in parts.values()) or sum(parts.values(), ZERO) > left:
        raise ValueError(f"the parts of order {order_id} must be positive and fit in what is left of it ({left})")
    for e, a in parts.items():
        if e is not None and conn.execute("SELECT 1 FROM execution e LEFT JOIN execution_close c USING (execution_id) WHERE e.execution_id = ? AND c.execution_id IS NULL",
                                          (e,)).fetchone() is None:
            raise ValueError("this decision is closed or does not exist")
        conn.execute("INSERT INTO order_link (order_id, execution_id, amount, confirmed_at_utc) VALUES (?, ?, ?, ?)",
                     (order_id, e, str(a), datetime.now(timezone.utc).isoformat()))


def confirm_form(conn: sqlite3.Connection, form: dict[str, list[str]]) -> int:
    """The owner's click on "Confirm": the form of the page of the orders to link. For each ticked order (`confirm`), either the whole of what is
    left goes to the execution chosen in `to_<order>` (or to none), or the amounts typed in `part_<order>_<execution or none>` are used. All or nothing.
    Returns the number of orders linked."""
    rows = {r["order_id"]: r for r in proposals(conn)["rows"]}
    ticked = form.get("confirm", [])
    with conn:
        for oid in ticked:
            if oid not in rows:
                raise ValueError(f"order {oid} is not waiting to be linked")
            link(conn, oid, _parts(form, oid, rows[oid]["remaining"]))
    return len(ticked)


def _parts(form: dict[str, list[str]], oid: str, remaining: Decimal) -> dict[int | None, Decimal]:
    try:
        parts = {None if k[len(f"part_{oid}_"):] == NONE else int(k[len(f"part_{oid}_"):]): Decimal(v[-1].strip().replace(",", "."))
                 for k, v in form.items() if k.startswith(f"part_{oid}_") and v[-1].strip()}
        if not parts:
            to = form.get(f"to_{oid}", [NONE])[-1]
            parts = {None if to == NONE else int(to): remaining}
        return parts
    except (InvalidOperation, ValueError) as e:
        raise ValueError(f"an amount or a choice of order {oid} is not valid") from e


def unlink(conn: sqlite3.Connection, link_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM order_link WHERE link_id = ?", (link_id,))


def close(conn: sqlite3.Connection, execution_id: int, reason: str, note: str) -> None:
    """The owner says there is nothing more to do for this decision (`complete`) or that he gives it up (`abandoned`)."""
    if reason not in ("complete", "abandoned") or conn.execute("SELECT 1 FROM execution WHERE execution_id = ?", (execution_id,)).fetchone() is None:
        raise ValueError("close a decision that exists, as complete or abandoned")
    with conn:
        conn.execute("INSERT OR IGNORE INTO execution_close (execution_id, reason, note, closed_at_utc) VALUES (?, ?, ?, ?)",
                     (execution_id, reason, note.strip()[:300], datetime.now(timezone.utc).isoformat()))
