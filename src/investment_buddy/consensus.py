"""The joint opinion of several models on one pack (phase 3, docs/decisions.md 2026-11-26). Pure functions over the cards of
research_answer.card: nothing here reads the database.

Who counts: the first valid answer of each named model, if the model searched the web. Each answer was already judged by Python's
guardrails, so an ADD lowered to HOLD votes HOLD. The action is the median of the votes scored against the status quo; voters on both
sides of it give the status quo (nothing is bought or sold when the models contradict each other). Conviction and maximum buy price are
the minimum of all the voters. The medians and ranges of the figures are for display only: no decision rests on them."""

from statistics import median

SCORES = {"EXIT": -2, "TRIM": -1, "AVOID": -1, "HOLD": 0, "WATCH": 0, "ADD": 1, "BUY": 1}
ACTIONS = {True: {-2: "EXIT", -1: "TRIM", 0: "HOLD", 1: "ADD"}, False: {-1: "AVOID", 0: "WATCH", 1: "BUY"}}  # held or not: the status quo is 0
CONVICTIONS = ("low", "medium", "high")
COUNTED = "counted"
NOT_COUNTED = {"repeat": "not counted: this model already has a first answer", "no_web": "not counted: the model did not search the web",
               "unnamed": "not counted: the model is not named"}


def key(label: str) -> str:
    return label.strip().casefold()


def votes(answers: list[dict]) -> dict[int, str]:
    """{answer_id: COUNTED or the reason it does not count}, for the valid answers. Only the first answer of a model can count,
    whether or not it does: asking again until a model says what the owner hopes for must not change the result."""
    out, seen = {}, set()
    for a in sorted(answers, key=lambda a: a["answer_id"]):
        k = key(a["model_label"])
        if k == "n/a":
            out[a["answer_id"]] = NOT_COUNTED["unnamed"]
        elif k in seen:
            out[a["answer_id"]] = NOT_COUNTED["repeat"]
        else:
            seen.add(k)
            out[a["answer_id"]] = COUNTED if a["card"]["web_search_used"] else NOT_COUNTED["no_web"]
    return out


def _union(voters: list[dict], field: str) -> list[dict]:
    """The triggers of every voter, the identical ones once, with the models that gave them. Met for one model is met for all (same row)."""
    out = {}
    for v in voters:
        for t in v["card"][field]:
            k = (t["field"], t["op"], t["value"]) if "field" in t else ("manual", t["manual"])
            out.setdefault(k, {**t, "models": []})["models"].append(v["model"])
    return list(out.values())


def _spread(values: list[float]) -> dict:
    return {"median": median(values), "low": min(values), "high": max(values)}


def _joint_score(scores: list[int]) -> int:
    """The status quo (0) when the scores lie on both sides of it; else the middle score, or of the two middle ones the closest to 0."""
    scores = sorted(scores)
    if scores[0] < 0 < scores[-1]:
        return 0
    return min(scores[(len(scores) - 1) // 2: len(scores) // 2 + 1], key=abs)


THESIS_RANK = {"broken": 0, "weakened": 1, "intact": 2}  # the most pessimistic known status wins; unknown counts for nothing


def aggregate_review(voters: list[dict]) -> dict:
    """The joint opinion on a portfolio review, position by position with the rules of `aggregate`. voters: [{answer_id, model, card}], each card
    a research_answer.review_card (the same positions for all of them: the list comes from the pack). Orders are not computed here."""
    cards = [v["card"] for v in voters]
    n = len(voters)
    names = [v["model"] for v in voters]
    rows = []
    for ref in (r["ref"] for r in cards[0]["reviewed"]):
        per = [next(x for x in c["reviewed"] if x["ref"] == ref) for c in cards]
        scores = [SCORES[x["python_action"]] for x in per]
        score = _joint_score(scores)
        returns = [x["expected_return"] for x in per]
        known = [x["thesis_status"] for x in per if x["thesis_status"] in THESIS_RANK]
        rows.append({"ref": ref, "name": per[0]["name"], "weight": per[0]["weight"], "action": ACTIONS[True][score], "score": score,
                     "conviction": min((x["conviction"] for x in per), key=CONVICTIONS.index), "expected_return": _spread(returns),
                     "p_beat": _spread([x["p_beat"] for x in per]), "thesis_status": min(known, key=THESIS_RANK.get) if known else "unknown",
                     "needs_deep_dive": any(x["needs_deep_dive"] or x["action"] != "HOLD" for x in per), "votes": [(m, x["python_action"]) for m, x in zip(names, per)],
                     "disagreement": min(scores) < 0 < max(scores) or max(returns) > 0 > min(returns), "sector": per[0]["sector"], "isin": per[0]["isin"]})
    listed: dict[str, list[tuple[str, str]]] = {}  # ref -> (model, action) of every priority naming it
    for v in voters:
        for p in v["card"]["priorities"]:
            listed.setdefault(p["ref"], []).append((v["model"], p["action"]))
    by_ref = {r["ref"]: r for r in rows}
    priorities = []
    for ref, named in listed.items():
        row = by_ref.get(ref)
        if row is not None and row["score"] != 0:
            priorities.append({"ref": ref, "name": row["name"], "action": row["action"], "models": [m for m, _ in named], "kind": "order"})
        elif sum(a == "DEEP_DIVE" for _, a in named) * 2 > n:  # a deep dive is asked by a strict majority
            priorities.append({"ref": ref, "name": next((x["name"] for c in cards for x in (*c["reviewed"], *c["others"]) if x["ref"] == ref), ref),
                               "action": "DEEP_DIVE", "models": [m for m, a in named if a == "DEEP_DIVE"], "kind": "deep_dive"})
    weight = {r["ref"]: r["weight"] for r in rows}
    priorities.sort(key=lambda p: (-len(p["models"]), -weight.get(p["ref"], 0)))
    others = []
    for ref in (o["ref"] for o in cards[0]["others"]):
        per = [(m, next(x for x in c["others"] if x["ref"] == ref)) for m, c in zip(names, cards)]
        look = [(m, x) for m, x in per if x["status"] == "look"]
        others.append({"ref": ref, "name": per[0][1]["name"], "weight": per[0][1]["weight"], "status": "look" if look else "ok",
                       "note": look[0][1]["note"] if look else per[0][1]["note"], "models": [m for m, _ in look]})
    deploy = [c["cash"] for c in cards if c["cash"]["action"] == "deploy"]
    named: dict[str, int] = {}
    for c in deploy:
        for ref in c["candidates"]:
            named[ref] = named.get(ref, 0) + 1
    return {"n": n, "rows": rows, "priorities": priorities[:3], "others": others, "deploy": len(deploy) * 2 > n, "deploying": len(deploy),
            "candidates": sorted(named, key=lambda r: -named[r])[:5], "named": named,
            "disagreement": [r["ref"] for r in rows if r["disagreement"]], "voters": [{"answer_id": v["answer_id"], "model": v["model"]} for v in voters],
            "risks": [{"model": v["model"], **r} for v in voters for r in v["card"]["risks"]]}


def aggregate_triage(voters: list[dict]) -> dict:
    """The joint opinion on a triage (owner, 2026-11-27): the final list holds every stock that at least one voter picked (`pick`), the most picked first;
    among the equally picked, the one whose pick came earlier in the lists of the models that kept it, then the better ranked in the screen. The
    others are `dropped`, with the reason of each model. voters: [{answer_id, model, card}], each card a research_answer.triage_card of the same pack."""
    cards = [v["card"] for v in voters]
    n = len(voters)
    rows = []
    for ref, name in cards[0]["names"].items():  # the pack's order: best ranked first
        picked = [v["model"] for v, c in zip(voters, cards) if any(p["ref"] == ref for p in c["picks"])]
        dropped = [(v["model"], d["reason"]) for v, c in zip(voters, cards) for d in c["dropped"] if d["ref"] == ref]
        places = [[p["ref"] for p in c["picks"]].index(ref) for c in cards if any(p["ref"] == ref for p in c["picks"])]
        rows.append({"ref": ref, "name": name, "rank": cards[0]["ranks"].get(ref), "picked_by": picked, "dropped_by": dropped,
                     "status": "pick" if picked else "dropped", "place": sum(places) / len(places) if places else None})
    rows.sort(key=lambda r: (-len(r["picked_by"]), r["place"] if r["place"] is not None else 0))  # stable: the rank of the screen settles the rest
    return {"n": n, "rows": rows, "voters": [{"answer_id": v["answer_id"], "model": v["model"]} for v in voters],
            "comments": [{"model": v["model"], "text": c["comment"]} for v, c in zip(voters, cards)]}


def aggregate(voters: list[dict], held: bool) -> dict:
    """voters: [{answer_id, model, card}], at least one. The action after Python's guardrails of each answer, their joint figures,
    the reasons the models disagree, and whether the lack of agreement is what leaves the action at the status quo."""
    cards = [v["card"] for v in voters]
    scores = sorted(SCORES[c["python_action"]] for c in cards)
    score = _joint_score(scores)
    prices = [c["max_buy_price"] for c in cards if c["max_buy_price"] is not None]
    returns = [c["expected_return"] for c in cards]
    disagreement = []
    if scores[0] < 0 < scores[-1]:
        disagreement.append("the models stand on both sides of the status quo")
    if max(c["fair_value"]["low"] for c in cards) > min(c["fair_value"]["high"] for c in cards):
        disagreement.append("the fair value ranges of two models do not overlap")
    if max(returns) > 0 > min(returns):
        disagreement.append("the models disagree on the sign of the expected return")
    return {
        "n": len(voters), "action": ACTIONS[held][score], "conviction": min((c["conviction"] for c in cards), key=CONVICTIONS.index),
        "max_buy_price": min(prices) if prices else None, "close": cards[0]["close"], "currency": cards[0]["currency"],
        "expected_return": _spread(returns), "p_beat": _spread([c["p_beat"] for c in cards]), "disagreement": disagreement,
        "undecided": score == 0 and any(scores),  # the status quo, while someone wants to move
        "kill": _union(voters, "kill"), "entry": _union(voters, "entry"),
        "voters": [{"answer_id": v["answer_id"], "model": v["model"], "action": v["card"]["action"], "python_action": v["card"]["python_action"],
                    "conviction": v["card"]["conviction"], "expected_return": v["card"]["expected_return"], "p_beat": v["card"]["p_beat"],
                    "max_buy_price": v["card"]["max_buy_price"]} for v in voters],
    }
