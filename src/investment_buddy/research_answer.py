"""What the owner pastes back from the LLM (phase 3, docs/decisions.md 2026-11-25): extraction, validation, the decision card.

An answer is stored as received, valid or not, with its problems (insert-only). A valid one is checked against the pack it
answers, its small inconsistencies are repaired and reported (a fact without a source becomes a hypothesis, a trigger on a
field the pack does not have becomes a manual reminder). The card is derived on read: Python's own figures (expected
return, downside, reward/risk), the guardrails that can lower the action, and the owner's journal. Python never takes the
LLM's figures for granted and never lets it size a position."""

import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone

from pydantic import ValidationError

from investment_buddy import config, consensus, indicators, order_links, portfolio, research, research_models, screener, screening, sizing

FENCE = re.compile(r"```[ \t]*(?:json)?[ \t]*\n(.*?)\n[ \t]*```", re.S | re.I)
CHOICES = {"done": "Done", "not_done": "Not done", "disagree": "I disagree"}
LOWERED = {"BUY": "WATCH", "ADD": "HOLD"}  # what an action becomes when a guardrail stops it
MAX_TEXT = 200_000


def extract_json(text: str) -> str | None:
    """The last fenced block of the reply (the model may think before it), else what lies between the first { and the last }."""
    blocks = FENCE.findall(text)
    if blocks:
        return blocks[-1].strip()
    i, j = text.find("{"), text.rfind("}")
    return text[i:j + 1] if 0 <= i < j else None


def pack_row(conn: sqlite3.Connection, pack_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM research_pack WHERE pack_id = ?", (pack_id,)).fetchone()


def _pack_close(conn: sqlite3.Connection, pack: sqlite3.Row) -> tuple[float | None, bool]:
    """(the close the prices of an answer are judged against, whether it is IG's). The packs of the first prompt versions (1 and 2) have
    no price line: their close is TradingView's, in the listing currency, read in the capture they were built from."""
    price = research.pack_price(pack["pack_text"])
    if price:
        return price[0], True
    df = screener.load_run(conn, pack["run_id"])[1]
    hit = df[df["ticker"] == pack["ticker"]]
    close = hit.iloc[0].get("close") if len(hit) else None
    return (float(close) if close is not None and close == close else None), False


def check(conn: sqlite3.Connection, pack: sqlite3.Row, text: str) -> dict:
    """Validate a reply against its pack: {json_text, errors, warnings, parsed}. `parsed` is the repaired answer, None if there is any error."""
    cfg = config.get().research
    out = {"json_text": None, "errors": [], "warnings": [], "parsed": None}
    errors = out["errors"]
    body = extract_json(text)
    if body is None:
        errors.append("no JSON block found in the reply")
        return out
    out["json_text"] = body
    try:
        obj = json.loads(body)
    except json.JSONDecodeError as e:
        errors.append(f"the JSON does not parse: {e.msg} (line {e.lineno}, column {e.colno})")
        return out
    try:
        ans = research_models.CONTRACTS[pack["contract"].split("/")[0]].model_validate(obj)
    except ValidationError as e:
        errors += [f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors()[:15]]
        return out

    if ans.pack_id != pack["pack_id"]:
        errors.append(f"pack_id is {ans.pack_id}, the pack of this page is {pack['pack_id']}: the reply answers another pack")
    if ans.contract != pack["contract"]:
        errors.append(f"contract is {ans.contract}, expected {pack['contract']}")
    if ans.as_of.isoformat() != pack["as_of_utc"][:10]:
        errors.append(f"as_of is {ans.as_of}, expected {pack['as_of_utc'][:10]}")
    if pack["contract"].startswith("triage/"):
        return _check_triage(pack, ans, obj, out)
    if pack["contract"].startswith("market_brief/"):
        return _check_brief(pack, ans, obj, out)
    if pack["contract"].startswith("portfolio_review/"):
        return _check_review(pack, ans, obj, out)
    r, forecast, decision = ans.result, ans.result.forecast, ans.result.decision
    if forecast.horizon_months != cfg.horizon_months:
        errors.append(f"horizon_months is {forecast.horizon_months}, expected {cfg.horizon_months}")
    ids = [s.id for s in ans.sources]
    if len(set(ids)) != len(ids):
        errors.append("two sources share the same id")
    cited = ({i for claim in getattr(r, "evidence", []) for i in claim.src} | {i for risk in getattr(r, "risks", []) for i in risk.src}
             | {i for s in getattr(r, "vs_consensus", []) for i in s.src} | {c.src for c in ans.data_conflicts})  # an update after results has no evidence nor risks
    if cited - set(ids):
        errors.append(f"cited source ids missing from `sources`: {', '.join(sorted(cited - set(ids)))}")
    close, from_ig = _pack_close(conn, pack)
    if from_ig and forecast.currency != config.get().general.currency:
        errors.append(f"forecast.currency is {forecast.currency}, expected {config.get().general.currency}: the prices are IG's, in euros")
    if close and close > 0:
        lo, hi = cfg.guardrails.price_range
        prices = {**{s.case: s.price for s in forecast.scenarios}, "fair_value.low": forecast.fair_value.low, "fair_value.high": forecast.fair_value.high}
        off = [k for k, v in prices.items() if not lo * close <= v <= hi * close]
        if off:
            errors.append(f"prices out of range ({lo:g} to {hi:g} times the pack's close of {close:g}): {', '.join(off)}")
    if not ans.as_of < decision.review_by <= ans.as_of + timedelta(days=cfg.horizon_months * 31):
        errors.append(f"review_by {decision.review_by} is not within {cfg.horizon_months} months after {ans.as_of}")
    held = "\nHeld: yes" in pack["pack_text"]
    allowed = ("HOLD", "ADD", "TRIM", "EXIT") if held else ("BUY", "WATCH", "AVOID")
    if decision.action not in allowed:
        errors.append(f"action {decision.action} does not fit a stock that is {'held' if held else 'not held'}: expected one of {', '.join(allowed)}")
    if errors:
        return out

    out["warnings"] += [f"too long, kept whole: {n}" for n in research_models.length_notes(type(ans), obj)]  # a limit is flagged, never a refusal
    data = ans.model_dump(mode="json")
    facts = [c for c in data["result"].get("evidence", []) if c["kind"] == "fact" and not c["src"]]
    for c in facts:
        c["kind"] = "hypothesis"
    if facts:
        out["warnings"].append(f"{len(facts)} fact(s) without a source were turned into hypotheses")
    bare = [s for s in getattr(r, "vs_consensus", []) if not s.src]
    if bare:
        out["warnings"].append(f"{len(bare)} figure(s) of the results without a source")
    vocabulary = {*indicators.names(), *(f for fields in cfg.deep_dive.sections.values() for f in fields)}
    for key in ("entry_conditions", "kill_criteria"):
        for i, t in enumerate(data["result"]["decision"][key]):
            if "field" in t and t["field"] not in vocabulary:
                out["warnings"].append(f"{key}: {t['field']} is not a field of the pack, kept as a manual reminder")
                data["result"]["decision"][key][i] = {"manual": f"{t['field']} {t['op']} {t['value']:g}: {t['why']}"[:200]}
    out["parsed"] = data
    return out


def _check_triage(pack: sqlite3.Row, ans, obj: dict, out: dict) -> dict:
    """The checks of a triage: every stock of the pack is sorted exactly once, and nothing else. The number of picks is flagged, never refused."""
    errors, r = out["errors"], ans.result
    ids = [s.id for s in ans.sources]
    if len(set(ids)) != len(ids):
        errors.append("two sources share the same id")
    cited = {i for x in (*r.picks, *r.dropped) for i in x.src} | {c.src for c in ans.data_conflicts}
    if cited - set(ids):
        errors.append(f"cited source ids missing from `sources`: {', '.join(sorted(cited - set(ids)))}")
    want = research.pack_refs(pack["pack_text"], "Stocks to sort")
    given = [x.ref for x in (*r.picks, *r.dropped)]
    if len(set(given)) != len(given):
        errors.append("a stock is sorted twice (in `picks` and `dropped`, or twice in one)")
    if [x for x in want if x not in given]:
        errors.append(f"not sorted: {', '.join(x for x in want if x not in given)}")
    if set(given) - set(want):
        errors.append(f"not a row of the pack's table: {', '.join(sorted(set(given) - set(want)))}")
    if errors:
        return out
    out["warnings"] += [f"too long, kept whole: {n}" for n in research_models.length_notes(type(ans), obj)]
    if not 2 <= len(r.picks) <= 4:
        out["warnings"].append(f"{len(r.picks)} stock(s) picked: two to four were asked")
    out["parsed"] = ans.model_dump(mode="json")
    return out


def _check_brief(pack: sqlite3.Row, ans, obj: dict, out: dict) -> dict:
    """The checks of a world briefing: every ref it names is a line of the pack, every source it cites is listed. What only deserves a note (an event
    without source or outside the window, too many events, a calendar in a daily briefing) is flagged, never refused."""
    errors, r, mc = out["errors"], ans.result, config.get().research.market_brief
    window = pack["profile"]
    ids = [s.id for s in ans.sources]
    if len(set(ids)) != len(ids):
        errors.append("two sources share the same id")
    cited = {i for x in (*r.events, *r.calendar) for i in x.src} | {c.src for c in ans.data_conflicts}
    if cited - set(ids):
        errors.append(f"cited source ids missing from `sources`: {', '.join(sorted(cited - set(ids)))}")
    lines = set(research.pack_refs(pack["pack_text"], "Lines"))
    named = {a.ref for e in r.events for a in e.affected} | {c.ref for c in r.calendar if c.ref}
    if named - lines:
        errors.append(f"not a row of the table 'Lines' of the pack: {', '.join(sorted(named - lines))}")
    if errors:
        return out
    out["warnings"] += [f"too long, kept whole: {n}" for n in research_models.length_notes(type(ans), obj)]
    today = ans.as_of
    first = today - timedelta(days=mc.window_days[window])
    for e in r.events:
        if not e.src:
            out["warnings"].append(f"event without a source: {e.title[:60]}")
        if not first <= e.date <= today:
            out["warnings"].append(f"event dated {e.date}, outside the window {first} to {today}: {e.title[:60]}")
    if len(r.events) > mc.max_events[window]:
        out["warnings"].append(f"{len(r.events)} events: at most {mc.max_events[window]} were asked")
    if window == "daily" and r.calendar:
        out["warnings"].append("a daily briefing has no calendar: it is kept but not asked for")
    out["parsed"] = ans.model_dump(mode="json")
    return out


def _check_review(pack: sqlite3.Row, ans, obj: dict, out: dict) -> dict:
    """The checks of a portfolio review: the model judged exactly the positions the pack asked for, and every ref it names is a ref of the pack."""
    errors, r, text = out["errors"], ans.result, pack["pack_text"]
    ids = [s.id for s in ans.sources]
    if len(set(ids)) != len(ids):
        errors.append("two sources share the same id")
    cited = {i for risk in r.portfolio_risks for i in risk.src} | {c.src for c in ans.data_conflicts}
    if cited - set(ids):
        errors.append(f"cited source ids missing from `sources`: {', '.join(sorted(cited - set(ids)))}")
    expected = {"reviewed": research.pack_refs(text, "Positions to judge"), "others": research.pack_refs(text, "Other positions")}
    given = {"reviewed": [x.ref for x in r.reviewed], "others": [x.ref for x in r.others]}
    for key, want in expected.items():
        if len(set(given[key])) != len(given[key]):
            errors.append(f"{key}: a ref is given twice")
        if [x for x in want if x not in given[key]]:
            errors.append(f"{key}: missing {', '.join(x for x in want if x not in given[key])}")
        if set(given[key]) - set(want):
            errors.append(f"{key}: not a row of the pack's table: {', '.join(sorted(set(given[key]) - set(want)))}")
    held = {*expected["reviewed"], *expected["others"]}
    action = {x.ref: x.action for x in r.reviewed}
    for p in r.priorities:
        if p.ref not in held:
            errors.append(f"priorities: {p.ref} is not a position of the pack")
        elif p.action != "DEEP_DIVE" and action.get(p.ref) != p.action:
            errors.append(f"priorities: {p.ref} is {p.action}, but its action in `reviewed` is {action.get(p.ref, 'not given')}")
    if set(r.cash_use.candidates) - set(research.pack_refs(text, "Candidates for the cash")):
        errors.append("cash_use.candidates: a ref is not a row of the pack's candidates")
    stray = ({ref for risk in r.portfolio_risks for ref in risk.refs} | {ref for m in r.macro_sensitivity for ref in m.impact}) - held
    if stray:
        errors.append(f"portfolio_risks or macro_sensitivity name refs that are not positions of the pack: {', '.join(sorted(stray))}")
    if errors:
        return out
    out["warnings"] += [f"too long, kept whole: {n}" for n in research_models.length_notes(type(ans), obj)]
    data = ans.model_dump(mode="json")
    facts = [x for x in data["result"]["portfolio_risks"] if x["kind"] == "fact" and not x["src"]]
    for x in facts:
        x["kind"] = "hypothesis"
    if facts:
        out["warnings"].append(f"{len(facts)} fact(s) without a source were turned into hypotheses")
    out["parsed"] = data
    return out


def store_answer(conn: sqlite3.Connection, pack_id: str, raw_text: str, model_label: str) -> int:
    """Keep a pasted reply (valid or not) and return its id. Raises ValueError if the pack is not stored or the text is unusable."""
    pack = pack_row(conn, pack_id)
    if pack is None:
        raise ValueError("this pack is not stored: copy its prompt first")
    if not raw_text.strip() or len(raw_text) > MAX_TEXT:
        raise ValueError(f"paste the reply of the model (at most {MAX_TEXT:,} characters)")
    res = check(conn, pack, raw_text)
    with conn:
        return conn.execute(
            "INSERT INTO research_response (pack_id, received_at_utc, model_label, raw_text, json_text, valid, errors_json, warnings_json, parsed_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (pack_id, datetime.now(timezone.utc).isoformat(), model_label.strip()[:40] or "n/a", raw_text, res["json_text"], int(not res["errors"]),
             json.dumps(res["errors"]), json.dumps(res["warnings"]), json.dumps(res["parsed"]) if res["parsed"] else None)).lastrowid


def repair_prompt(errors: list[str]) -> str:
    """What to paste in the same conversation to get a corrected answer."""
    return ("Your last JSON answer was not accepted by the investor's software. Problems:\n" + "\n".join(f"- {e}" for e in errors) +
            "\n\nReturn the complete corrected answer, same contract (same pack_id, same fields), as exactly one fenced json block holding the "
            "whole object, and nothing after it. Change only what is needed to fix these problems: do not change your analysis.")


def record_decision(conn: sqlite3.Connection, answer_id: int, choice: str, note: str, subject: str | None = None) -> None:
    """The owner's reply to a valid answer. Insert-only: a later reply does not erase the earlier one. On a portfolio review the reply is
    about one of its priorities (`subject`: the ref of the position); on a deep dive there is no subject."""
    row = conn.execute("SELECT r.valid, r.parsed_json, r.pack_id, p.contract FROM research_response r JOIN research_pack p USING (pack_id) WHERE r.answer_id = ?",
                       (answer_id,)).fetchone()
    if choice not in CHOICES or row is None or not row["valid"]:
        raise ValueError("a decision answers a valid answer, with one of: " + ", ".join(CHOICES))
    if row["contract"].startswith("triage/"):
        raise ValueError("a triage has no decision: analyse the stocks it keeps with a deep dive")
    if row["contract"].startswith("market_brief/"):
        raise ValueError("a briefing has no decision: it only tells what to look at")
    review = row["contract"].startswith("portfolio_review/")
    if review != bool(subject) or (review and subject not in {x["ref"] for x in json.loads(row["parsed_json"])["result"]["priorities"]}):
        raise ValueError("a decision on a portfolio review is about one of its priorities, and a decision on a deep dive about none")
    followed = None  # what a "Done" asks of the owner: the order Python suggested, to be linked to the orders that carry it out
    if choice == "done":
        pack, data = pack_row(conn, row["pack_id"]), json.loads(row["parsed_json"])
        if review:
            p = next(x for x in review_card(conn, pack, data)["priorities"] if x["ref"] == subject)
            followed = (subject, p["name"], p["order"])
        else:
            followed = (pack["isin"] or pack["ticker"], pack["ticker"], card(conn, pack, data)["order"])
    with conn:
        decision_id = conn.execute("INSERT INTO decision (answer_id, choice, note, decided_at_utc, subject) VALUES (?, ?, ?, ?, ?)",
                                   (answer_id, choice, note.strip()[:300], datetime.now(timezone.utc).isoformat(), subject or None)).lastrowid
        if followed:
            order_links.open_execution(conn, "answer", decision_id, *followed)


def delete_answer(conn: sqlite3.Connection, answer_id: int) -> str | None:
    """Remove an answer and the owner's decisions on it. Returns the id of its pack, None if there was no such answer.
    The one place where research data is erased, on the owner's explicit click: these are working notes, not records of IG."""
    row = conn.execute("SELECT pack_id FROM research_response WHERE answer_id = ?", (answer_id,)).fetchone()
    if row is None:
        return None
    with conn:
        order_links.forget(conn, "answer", [r[0] for r in conn.execute("SELECT decision_id FROM decision WHERE answer_id = ?", (answer_id,))])
        conn.execute("DELETE FROM decision WHERE answer_id = ?", (answer_id,))
        conn.execute("DELETE FROM research_response WHERE answer_id = ?", (answer_id,))
    return row["pack_id"]


def delete_pack(conn: sqlite3.Connection, pack_id: str) -> bool:
    """Remove a pack with all its answers and decisions. True if the pack existed."""
    with conn:
        order_links.forget(conn, "joint", [r[0] for r in conn.execute("SELECT decision_id FROM consensus_decision WHERE pack_id = ?", (pack_id,))])
        order_links.forget(conn, "answer", [r[0] for r in conn.execute(
            "SELECT decision_id FROM decision WHERE answer_id IN (SELECT answer_id FROM research_response WHERE pack_id = ?)", (pack_id,))])
        conn.execute("DELETE FROM consensus_decision WHERE pack_id = ?", (pack_id,))
        conn.execute("DELETE FROM decision WHERE answer_id IN (SELECT answer_id FROM research_response WHERE pack_id = ?)", (pack_id,))
        conn.execute("DELETE FROM research_response WHERE pack_id = ?", (pack_id,))
        return conn.execute("DELETE FROM research_pack WHERE pack_id = ?", (pack_id,)).rowcount == 1


def models(conn: sqlite3.Connection) -> list[str]:
    """The model names already typed, the most recently used first (offered when the owner names the model of a new reply)."""
    return [r[0] for r in conn.execute("SELECT model_label FROM research_response WHERE model_label != 'n/a' GROUP BY model_label ORDER BY MAX(answer_id) DESC")]


STATUS_ORDER = ("waiting", "to_decide", "done")


def packs(conn: sqlite3.Connection, limit: int = 20) -> list[dict]:
    """The stored packs, newest first, each with its status: waiting for a valid answer, to decide (a valid answer and no reply of the owner
    yet), or done. A triage has no decision, so a valid answer finishes it. STATUS_ORDER is the order the pages group them in."""
    rows = [dict(r) for r in conn.execute(
        "SELECT p.pack_id, p.ticker, p.contract, p.as_of_utc, substr(p.pack_text, instr(p.pack_text, '- instrument: '), 240) AS head, (SELECT COUNT(*) FROM research_response r WHERE r.pack_id = p.pack_id) AS answers, "
        "(SELECT COUNT(*) FROM research_response r WHERE r.pack_id = p.pack_id AND r.valid = 1) AS valid, "
        "(SELECT COUNT(*) FROM decision d JOIN research_response r USING (answer_id) WHERE r.pack_id = p.pack_id) "
        "+ (SELECT COUNT(*) FROM consensus_decision c WHERE c.pack_id = p.pack_id) AS decisions FROM research_pack p "
        "WHERE p.contract NOT LIKE 'market_brief/%' ORDER BY p.stored_at_utc DESC LIMIT ?", (limit,))]
    for r in rows:
        r["kind"], r["name"] = r["contract"].split("/")[0], pack_name(r.pop("head"))
        r["status"] = "waiting" if not r["valid"] else "done" if r["decisions"] or r["kind"] == "triage" else "to_decide"
    return rows


def _met(trigger: dict, row: dict | None) -> bool | None:
    """True or False if a measurable trigger can be read in the latest capture, None for a manual one or a missing value."""
    if "field" not in trigger or row is None:
        return None
    v = row.get(trigger["field"])
    if not isinstance(v, (int, float)) or v != v:
        return None
    return bool(screening.OPS[trigger["op"]](v, trigger["value"]))


def card(conn: sqlite3.Connection, pack: sqlite3.Row, data: dict, now: datetime | None = None) -> dict:
    """The decision card of a valid answer: the LLM's action next to Python's figures, with the guardrails applied."""
    cfg = config.get().research
    g = cfg.guardrails
    now = now or datetime.now(timezone.utc)
    res, d, f = data["result"], data["result"]["decision"], data["result"]["forecast"]
    close_pack, from_ig = _pack_close(conn, pack)
    latest = screener.latest_run(conn)
    tv = None
    if latest:
        hit = latest[1][latest[1]["ticker"] == pack["ticker"]]
        tv = hit.iloc[0].to_dict() if len(hit) else None
    live = research.ig_figures(conn, pack["isin"])  # IG's latest bars: today's close, and the figures a trigger may name
    close = ((live or {}).get("close") if from_ig else None) or close_pack  # an old pack's prices are in another currency: IG's close would not fit them
    row = {**(tv or {}), **(live or {})}  # what a trigger of the answer is read against
    scenarios = []
    for s in f["scenarios"]:
        scenarios.append({**s, "ret": (s["price"] / close - 1) * 100})
    by = {s["case"]: s for s in scenarios}
    expected = sum(s["p"] * s["price"] for s in scenarios)
    bear, bull = by["bear"]["price"], by["bull"]["price"]
    reward_risk = (bull - close) / (close - bear) if bear < close < bull else None

    ranked = None
    if latest and tv is not None and pack["profile"]:  # a stock chosen without a screen has no screen to fail
        try:
            p = screening.load_profile(conn, pack["profile"])
        except ValueError:
            p = screening.default_profile()
        ev = screener.evaluated(conn, latest[0]["run_id"], p).set_index("ticker")
        ranked = pack["ticker"] in ev.index and ev.loc[pack["ticker"], "status"] == "ranked"

    reasons = []
    if d["action"] in LOWERED:
        if expected <= close:
            reasons.append("the expected return is not positive")
        if f["p_beat_benchmark"] < g.min_p_beat_benchmark:
            reasons.append("the probability of beating the benchmark is below the minimum")
        if d["max_buy_price"] is not None and close > d["max_buy_price"]:
            reasons.append("the close is above the maximum buy price")
        if ranked is False:
            reasons.append("the stock no longer passes the screen")
    order = sizing.suggest(conn, pack["isin"], (tv or {}).get("sector"), LOWERED[d["action"]] if reasons else d["action"], d["conviction"])
    kill = [{**t, "met": _met(t, row)} for t in d["kill_criteria"]]
    entry = [{**t, "met": _met(t, row)} for t in d["entry_conditions"]]
    age = (now - datetime.fromisoformat(pack["as_of_utc"])).days
    flags = []
    if any(t["met"] for t in kill) or res.get("kill_criteria_hit"):
        flags.append("a kill criterion is met: review the thesis")
    if res.get("thesis_status") == "broken":
        flags.append("the results broke the thesis")
    if any(t["met"] for t in entry):
        flags.append("an entry condition is met")
    if age > g.max_pack_age_days:
        flags.append("the pack is older than the maximum age: build a new one")
    if data["data_conflicts"]:
        flags.append("the answer disagrees with the pack on some figures: check them")
    return {
        "action": d["action"], "conviction": d["conviction"], "python_action": LOWERED[d["action"]] if reasons else d["action"], "reasons": reasons,
        "flags": flags, "order": order, "age_days": age, "currency": f["currency"], "close": close, "close_pack": close_pack, "max_buy_price": d["max_buy_price"],
        "expected_price": expected, "expected_return": (expected / close - 1) * 100, "reward_risk": reward_risk, "scenarios": scenarios,
        "p_beat": f["p_beat_benchmark"], "fair_value": f["fair_value"], "base_rate": f["base_rate"], "horizon": f["horizon_months"],
        "why": d["why"], "review_by": d["review_by"], "kill": kill, "entry": entry, "thesis": res.get("thesis"), "evidence": res.get("evidence", []),
        "risks": res.get("risks", []), "pre_mortem": res.get("pre_mortem"), "kpis": res.get("kpis_to_watch", []),
        "earnings": {k: res[k] for k in ("vs_consensus", "guidance", "management_tone", "thesis_status", "kill_criteria_hit")} if "vs_consensus" in res else None,
        "sources": data["sources"],
        "conflicts": data["data_conflicts"], "missing": data["missing"], "web_search_used": data["web_search_used"],
    }


def review_card(conn: sqlite3.Connection, pack: sqlite3.Row, data: dict, now: datetime | None = None) -> dict:
    """The card of a valid portfolio review: the model's action on each position next to Python's rules, the weights of the latest snapshot, and an
    order only for a priority or an EXIT (the others wait for a deep dive). IG's gain of a position sold is shown to the owner, never sent to the model."""
    cfg = config.get().research
    g, sz = cfg.guardrails, cfg.sizing
    now = now or datetime.now(timezone.utc)
    h = portfolio.holdings(conn)
    held = {r["ref"]: r for r in h["rows"]} if h else {}
    res, text = data["result"], pack["pack_text"]
    names = {row[0]: row[1] for title in ("Positions to judge", "Other positions", "Candidates for the cash") for row in research.pack_table(text, title)}
    prio = {x["ref"]: x for x in res["priorities"]}
    rows = []
    for x in res["reviewed"]:
        pos, reasons = held.get(x["ref"]), []
        if x["action"] == "ADD":
            if x["expected_return_pct"] <= 0:
                reasons.append("the expected return is not positive")
            if x["p_beat_benchmark"] < g.min_p_beat_benchmark:
                reasons.append("the probability of beating the benchmark is below the minimum")
            cap = portfolio.stock_cap(h["rows"], pos) if pos else None  # an ETF has none; one stock at a time may go above the usual cap
            if cap is not None and pos["weight"] >= cap:
                reasons.append("the maximum weight of a stock is reached")
            if pos and pos["sector"] and h["sectors"][pos["sector"]] >= float(sz.max_sector_weight_pct):
                reasons.append("the maximum weight of the sector is reached")
        action = "HOLD" if reasons else x["action"]
        order = None
        if pos is not None and ((x["ref"] in prio and prio[x["ref"]]["action"] != "DEEP_DIVE") or action == "EXIT"):
            order = sizing.suggest(conn, pos["isin"], pos["sector"], action, x["conviction"])
            if order["kind"] == "sell":
                order["pnl_amount"], order["pnl_ratio"] = pos["pnl_amount"], pos["pnl_ratio"]
        rows.append({"ref": x["ref"], "name": names.get(x["ref"], x["ref"]), "weight": pos["weight"] if pos else None, "sector": pos["sector"] if pos else None,
                     "isin": pos["isin"] if pos else None, "action": x["action"], "python_action": action, "reasons": reasons, "conviction": x["conviction"],
                     "thesis_status": x["thesis_status"], "expected_return": x["expected_return_pct"], "p_beat": x["p_beat_benchmark"],
                     "needs_deep_dive": x["needs_deep_dive"] or x["action"] != "HOLD", "why": x["why"], "priority": x["ref"] in prio, "order": order})
    order_of = {r["ref"]: r["order"] for r in rows}
    cash = h["cash"] if h else None
    flags = []
    if (now - datetime.fromisoformat(pack["as_of_utc"])).days > g.max_pack_age_days:
        flags.append("the pack is older than the maximum age: build a new one")
    if h and h["snapshot"]["captured_at_utc"] > pack["as_of_utc"]:
        flags.append("the account was captured again since this pack: its weights may have moved")
    if data["data_conflicts"]:
        flags.append("the answer disagrees with the pack on some figures: check them")
    return {"reviewed": rows, "currency": h["snapshot"]["currency"] if h else config.get().general.currency, "flags": flags,
            "others": [{"ref": o["ref"], "name": names.get(o["ref"], o["ref"]), "weight": held[o["ref"]]["weight"] if o["ref"] in held else None,
                        "status": o["status"], "note": o["note"]} for o in res["others"]],
            "priorities": [{"ref": x["ref"], "name": names.get(x["ref"], x["ref"]), "action": x["action"], "why": x["why"], "order": order_of.get(x["ref"])}
                           for x in res["priorities"]],
            "cash": {**res["cash_use"], "amount": cash, "can_deploy": cash is not None and cash >= sz.min_order_eur,
                     "named": [{"ref": c, "name": names.get(c, c)} for c in res["cash_use"]["candidates"]]},
            "risks": res["portfolio_risks"], "macro": res["macro_sensitivity"], "names": names, "web_search_used": data["web_search_used"], "sources": data["sources"],
            "conflicts": data["data_conflicts"], "missing": data["missing"]}


def triage_card(conn: sqlite3.Connection, pack: sqlite3.Row, data: dict, now: datetime | None = None) -> dict:
    """The card of a valid triage: the stocks kept for a deep dive and those dropped with their reason, by name, next to the rank of the screen."""
    now = now or datetime.now(timezone.utc)
    table = research.pack_table(pack["pack_text"], "Stocks to sort")
    names, ranks = {row[0]: row[1] for row in table}, {row[0]: row[4] for row in table}
    res, flags = data["result"], []
    if (now - datetime.fromisoformat(pack["as_of_utc"])).days > config.get().research.guardrails.max_pack_age_days:
        flags.append("the pack is older than the maximum age: build a new one")
    if data["data_conflicts"]:
        flags.append("the answer disagrees with the pack on some figures: check them")
    named = lambda xs: [{**x, "name": names.get(x["ref"], x["ref"]), "rank": ranks.get(x["ref"])} for x in xs]  # noqa: E731
    return {"picks": named(res["picks"]), "dropped": named(res["dropped"]), "comment": res["screen_comment"], "flags": flags, "names": names, "ranks": ranks,
            "web_search_used": data["web_search_used"], "sources": data["sources"], "conflicts": data["data_conflicts"], "missing": data["missing"]}


SIGN = {"up": 1, "down": -1, "mixed": 0}


def brief_card(conn: sqlite3.Connection, pack: sqlite3.Row, data: dict, now: datetime | None = None) -> dict:
    """The card of a valid world briefing: each event with the lines it may move, their weight in the account (the pack's) and what share of the
    account the event touches; the results dates the TradingView capture already knew (verified) next to the model's calendar (to verify)."""
    now = now or datetime.now(timezone.utc)
    mc, window = config.get().research.market_brief, pack["profile"]
    lines = {row[0]: {"name": row[1], "kind": row[2], "weight": float(row[3])} for row in research.pack_table(pack["pack_text"], "Lines")}
    res, events = data["result"], []
    for e in res["events"]:
        by = {a["ref"]: {**a, "name": lines.get(a["ref"], {}).get("name", a["ref"]), "weight": lines.get(a["ref"], {}).get("weight", 0.0)} for a in e["affected"]}
        events.append({**e, "affected": list(by.values()), "touched": sum(a["weight"] for a in by.values()),
                       "net": sum(SIGN[a["direction"]] * a["weight"] for a in by.values())})
    calendar = [{**c, "name": lines.get(c["ref"], {}).get("name") if c["ref"] else None} for c in sorted(res["calendar"], key=lambda c: c["date"])]
    known = [{"ref": row[0], "name": row[1], "date": row[2]} for row in research.pack_table(pack["pack_text"], "Results already known") if len(row) == 3]
    flags = []
    if (now - datetime.fromisoformat(pack["as_of_utc"])).days > mc.window_days[window]:
        flags.append("the briefing is older than its window: build a new one")
    if data["data_conflicts"]:
        flags.append("the answer disagrees with the pack on some figures: check them")
    return {"window": window, "events": events, "calendar": calendar, "known": known, "one_line": res["one_line"], "flags": flags,
            "web_search_used": data["web_search_used"], "sources": data["sources"], "conflicts": data["data_conflicts"], "missing": data["missing"]}


def _joint_review(conn: sqlite3.Connection, pack: sqlite3.Row, answers: list[dict], voters: list[dict], decisions: list[dict]) -> dict:
    """The joint opinion on a review (consensus.aggregate_review) with the orders of its priorities and of its EXITs."""
    joint = consensus.aggregate_review(voters)
    h = portfolio.holdings(conn)
    pos = {r["ref"]: r for r in h["rows"]} if h else {}
    rows = {r["ref"]: r for r in joint["rows"]}

    def order(ref: str, action: str, conviction: str) -> dict | None:
        if ref not in pos:
            return None
        o = sizing.suggest(conn, pos[ref]["isin"], pos[ref]["sector"], action, conviction)
        if o["kind"] == "sell":
            o["pnl_amount"], o["pnl_ratio"] = pos[ref]["pnl_amount"], pos[ref]["pnl_ratio"]
        return o
    for p in joint["priorities"]:
        p["order"] = order(p["ref"], p["action"], rows[p["ref"]]["conviction"]) if p["kind"] == "order" else None
    listed = {p["ref"] for p in joint["priorities"]}
    for r in joint["rows"]:
        r["order"] = order(r["ref"], "EXIT", r["conviction"]) if r["action"] == "EXIT" and r["ref"] not in listed else None
    names = {row[0]: row[1] for row in research.pack_table(pack["pack_text"], "Candidates for the cash")}
    joint["candidates"] = [{"ref": c, "name": names.get(c, c), "models": joint["named"][c]} for c in joint["candidates"]]
    asked = {consensus.key(a["model_label"]) for a in answers}
    joint["unused"] = [m for m in models(conn) if consensus.key(m) not in asked] if joint["disagreement"] else []
    cash = h["cash"] if h else None
    joint["cash"] = cash
    joint["can_deploy"] = cash is not None and cash >= config.get().research.sizing.min_order_eur
    return joint | {"decisions": decisions, "kind": "portfolio_review"}


def _joint(conn: sqlite3.Connection, pack: sqlite3.Row, answers: list[dict], held: bool) -> dict:
    """The joint opinion of the answers that count (consensus.py), with the order Python suggests on it and the owner's replies to it.
    n is 0 when no answer counts."""
    status = consensus.votes([a for a in answers if a["valid"]])
    for a in answers:
        if a["valid"]:
            a["vote"] = status[a["answer_id"]]
    voters = [{"answer_id": a["answer_id"], "model": a["model_label"], "card": a["card"]} for a in reversed(answers) if a["valid"] and a["vote"] == consensus.COUNTED]  # oldest first
    decisions = [dict(d) | {"label": CHOICES[d["choice"]], "execution": order_links.progress(conn, "joint", d["decision_id"])} for d in conn.execute(
        "SELECT decision_id, choice, note, decided_at_utc, subject FROM consensus_decision WHERE pack_id = ? ORDER BY decision_id DESC", (pack["pack_id"],))]
    if not voters:
        return {"n": 0, "decisions": decisions}
    if pack["contract"].startswith("triage/"):
        return consensus.aggregate_triage(voters) | {"decisions": decisions, "kind": "triage"}
    if pack["contract"].startswith("portfolio_review/"):
        return _joint_review(conn, pack, answers, voters, decisions)
    joint = consensus.aggregate(voters, held)
    joint["reasons"], joint["python_action"] = [], joint["action"]
    if joint["action"] in LOWERED and joint["max_buy_price"] is not None and joint["close"] > joint["max_buy_price"]:  # the lowest maximum of all the voters
        joint["reasons"].append("the close is above the maximum buy price")
        joint["python_action"] = LOWERED[joint["action"]]
    joint["order"] = sizing.suggest(conn, pack["isin"], voters[0]["card"]["order"]["sector"], joint["python_action"], joint["conviction"])
    asked = {consensus.key(a["model_label"]) for a in answers}  # a model already asked on this pack, counted or not, cannot settle a tie
    joint["unused"] = [m for m in models(conn) if consensus.key(m) not in asked] if joint["undecided"] else []
    return joint | {"decisions": decisions}


def record_consensus_decision(conn: sqlite3.Connection, pack_id: str, choice: str, note: str, subject: str | None = None) -> None:
    """The owner's reply to the joint opinion, with the opinion as he saw it. Insert-only. On a portfolio review it is about one of the joint
    priorities (`subject`)."""
    data = view(conn, pack_id)
    joint = data and data["consensus"]
    if choice not in CHOICES or not joint or not joint["n"]:
        raise ValueError("a decision answers the joint opinion of at least one counted answer, with one of: " + ", ".join(CHOICES))
    pack = pack_row(conn, pack_id)
    if joint.get("kind") == "triage":
        raise ValueError("a triage has no decision: analyse the stocks it keeps with a deep dive")
    if joint.get("kind") == "portfolio_review":
        pr = next((x for x in joint["priorities"] if x["ref"] == subject), None)
        if pr is None:
            raise ValueError("a decision on a portfolio review is about one of the joint priorities")
        followed = (subject, pr["name"], pr["order"])
        snapshot = {"subject": subject, "name": pr["name"], "action": pr["action"], "models": pr["models"], "answers": [v["answer_id"] for v in joint["voters"]],
                    "order": {k: pr["order"][k] for k in ("kind", "amount", "note")} if pr["order"] else None, "disagreement": joint["disagreement"]}
    elif subject:
        raise ValueError("a decision on a deep dive is about no position")
    else:
        followed = (pack["isin"] or pack["ticker"], pack["ticker"], joint["order"])
        snapshot = {"action": joint["action"], "python_action": joint["python_action"], "reasons": joint["reasons"], "conviction": joint["conviction"],
                "max_buy_price": joint["max_buy_price"], "order": {k: joint["order"][k] for k in ("kind", "amount", "note")},
                "answers": [v["answer_id"] for v in joint["voters"]], "models": [v["model"] for v in joint["voters"]], "disagreement": joint["disagreement"]}
    with conn:
        decision_id = conn.execute("INSERT INTO consensus_decision (pack_id, choice, note, snapshot_json, decided_at_utc, subject) VALUES (?, ?, ?, ?, ?, ?)",
                                   (pack_id, choice, note.strip()[:300], json.dumps(snapshot, default=str), datetime.now(timezone.utc).isoformat(), subject or None)).lastrowid
        if choice == "done":
            order_links.open_execution(conn, "joint", decision_id, *followed)


def pack_name(pack_text: str) -> str | None:
    """The company of a deep-dive pack, from its line "- instrument: name (ticker, ISIN)"; None for the packs without one (review, triage, briefing)."""
    m = re.search(r"^- instrument: (.+) \([^()]*\)$", pack_text, re.M)
    return m[1] if m else None


def view(conn: sqlite3.Connection, pack_id: str) -> dict | None:
    """A stored pack and its answers, newest first, each with its card (valid) or its problems and repair prompt (invalid)."""
    pack = pack_row(conn, pack_id)
    if pack is None:
        return None
    kind = next((k for k in ("portfolio_review", "triage", "market_brief") if pack["contract"].startswith(k + "/")), "deep_dive")
    answers = []
    for r in conn.execute("SELECT * FROM research_response WHERE pack_id = ? ORDER BY answer_id DESC", (pack_id,)).fetchall():
        a = {k: r[k] for k in ("answer_id", "model_label", "received_at_utc", "valid")}
        a["errors"], a["warnings"] = json.loads(r["errors_json"]), json.loads(r["warnings_json"])
        if r["valid"]:
            a["card"] = {"portfolio_review": review_card, "triage": triage_card, "market_brief": brief_card}.get(kind, card)(conn, pack, json.loads(r["parsed_json"]))
            a["decisions"] = [dict(d) | {"label": CHOICES[d["choice"]], "execution": order_links.progress(conn, "answer", d["decision_id"])} for d in conn.execute(
                "SELECT decision_id, choice, note, decided_at_utc, subject FROM decision WHERE answer_id = ? ORDER BY decision_id DESC", (r["answer_id"],))]
        else:
            a["repair"] = repair_prompt(a["errors"])
        answers.append(a)
    held = "\nHeld: yes" in pack["pack_text"]
    joint = _joint(conn, pack, answers, held) if kind != "market_brief" and sum(a["valid"] for a in answers) >= 2 else None  # one answer is shown as it is; a briefing has no joint opinion
    # `consensus` exists from two valid answers, but only counted answers make a joint opinion: with none counted (unnamed models, no web search)
    # each answer keeps its own decision buttons
    return {"pack": dict(pack), "name": pack_name(pack["pack_text"]), "answers": answers, "models": models(conn), "held": held, "consensus": joint, "kind": kind,
            "joint_decides": bool(joint and joint["n"])}
