"""The steps of a long run as the owner sees them. The collector writes only the name of the step it is on ("transactions",
"instrument 3/12"); this turns it into the list of steps with what is done, what is on and what waits.
Nothing here knows more than that name: a step that is not in the list (starting, logging in) marks nothing."""
import re


def steps(order: list[tuple[str, str]], step: str) -> list[dict]:
    """[{label, state, detail}] for `order` = [(step name, label)], `step` the name the run last wrote. The steps before the current one
    are "done" (or were not needed in this run: a run skips what it already has), the current one carries its counter ("3/12") when the
    name has one, the others wait."""
    name, detail = re.fullmatch(r"(.*?)(?: (\d+(?:/\d+)?))?", step).groups()
    names = [n for n, _ in order]
    at = names.index(name) if name in names else -1
    return [{"label": label, "state": "done" if i < at else "current" if i == at else "todo", "detail": detail if i == at else None}
            for i, (_, label) in enumerate(order)]
