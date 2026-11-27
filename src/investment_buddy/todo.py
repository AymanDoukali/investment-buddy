"""What waits for the owner today: the answers of the briefing and the ledger in one list, most urgent first.
No rule of its own: every item is something the briefing or the ledger already says, only ordered and counted once."""


def onboarding(synced: bool, catalogue: bool, unclassified: int | None, screened: bool, analysed: bool) -> list[dict]:
    """The first-use checklist: [{key, done, optional}] in the order to do them. `unclassified` is None while no transactions were read.
    The first three steps are needed for the figures to be right; the last two only open the rest of the application."""
    return [{"key": "sync", "done": synced, "optional": False}, {"key": "catalogue", "done": catalogue, "optional": False},
            {"key": "deposits", "done": unclassified == 0, "optional": False},
            {"key": "screener", "done": screened, "optional": True}, {"key": "analysis", "done": analysed, "optional": True}]


def items(brief: dict | None, unclassified: dict | None) -> list[dict]:
    """[{kind, ...the fields of the briefing line}]: a broken rule, a kill criterion met, an entry condition met, a chance,
    results published, deposits to classify, orders to link, the capture to sort, a follow-up gone stale."""
    out: list[dict] = []
    if brief:
        out += [{"kind": "rule", **r} for r in brief["rules"]]
        out += [{"kind": "kill", **r} for r in brief["reached"] if r["kill"]]
        out += [{"kind": "entry", **r} for r in brief["reached"] if r["entry"]]
        out += [{"kind": "chance", **c} for c in brief["chances"]]
        out += [{"kind": "results", **p} for p in brief["published"]]
    if unclassified and unclassified["count"]:
        out.append({"kind": "credits", **unclassified})
    if brief:
        todo = brief["todo"]
        if todo["orders"]:
            out.append({"kind": "orders", "n": todo["orders"]})
        if todo["triage"]:
            out.append({"kind": "triage", **todo["triage"]})
        out += [{"kind": "stale", **s} for s in todo["stale"]]
    return out
