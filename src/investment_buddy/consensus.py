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


def aggregate(voters: list[dict], held: bool) -> dict:
    """voters: [{answer_id, model, card}], at least one. The action after Python's guardrails of each answer, their joint figures,
    the reasons the models disagree, and whether the lack of agreement is what leaves the action at the status quo."""
    cards = [v["card"] for v in voters]
    scores = sorted(SCORES[c["python_action"]] for c in cards)
    if scores[0] < 0 < scores[-1]:
        score = 0
    else:  # the middle value, or of the two middle values the one closest to the status quo
        score = min(scores[(len(scores) - 1) // 2: len(scores) // 2 + 1], key=abs)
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
