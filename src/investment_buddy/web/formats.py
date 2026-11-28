"""Numbers and dates written the way a reader of the page's language reads them ("3 501,70", "27 nov. 2026"). Display only:
the stored values, the inputs of the forms and the JSON of the charts do not go through here."""

import re
from datetime import date, datetime, timezone

_MONTHS = {"en": "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(),
           "fr": "janv. févr. mars avr. mai juin juil. août sept. oct. nov. déc.".split()}
_SPEC = re.compile(r"%(\+?)(?:\.(\d+))?([fd])|%%")  # the printf formats of the templates: %.2f, %+.1f, %.0f, %+d and %%


def number(x, lang: str, digits: int = 2, sign: bool = False) -> str:
    """A number with its thousands grouped; French: narrow no-break space and decimal comma. None or "" is n/a."""
    if x is None or x == "":
        return "n/a"
    try:
        v = float(x)
    except (TypeError, ValueError):
        return str(x)  # a text where a number was expected (a model's answer): shown as it is
    s = f"{v:{'+' if sign else ''},.{digits}f}"
    return s.replace(",", " ").replace(".", ",") if lang == "fr" else s


def nfmt(lang: str, spec: str, *args) -> str:
    """printf in the language of the page: nfmt("fr", "%+.1f %%", 12.34) gives "+12,3 %"."""
    values = iter(args)

    def one(m: re.Match) -> str:
        if m[0] == "%%":
            return "%"
        return number(next(values), lang, int(m[2] or 0) if m[3] == "f" else 0, bool(m[1]))
    return _SPEC.sub(one, spec)


def qty(x, lang: str) -> str:
    """A quantity with at most 4 decimals and no trailing zero (the exact one stays stored and in the title of its cell)."""
    s = number(x, lang, 4)
    return s.rstrip("0").rstrip(",.") if s != "n/a" else s


def _when(x) -> datetime | date | None:
    if isinstance(x, (datetime, date)):
        return x
    try:
        return datetime.fromisoformat(str(x).replace("Z", "+00:00")) if "T" in str(x) or " " in str(x).strip() else date.fromisoformat(str(x)[:10])
    except ValueError:
        return None


def day(x, lang: str) -> str:
    """A day: "27 nov. 2026" or "27 Nov 2026". A stored UTC time gives the day of this machine's clock; an unreadable value is shown as it is."""
    if x is None or x == "":
        return ""
    d = _when(x)
    if d is None:
        return str(x)
    if isinstance(d, datetime):
        d = (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone().date()
    return f"{d.day} {_MONTHS[lang][d.month - 1]} {d.year}"


def local(x, lang: str) -> str:
    """A stored UTC time as the wall clock of this machine (the owner's): "27 nov. 2026 10:34"."""
    d = _when(x)
    if not isinstance(d, datetime):
        return day(x, lang)
    d = (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone()
    return f"{d.day} {_MONTHS[lang][d.month - 1]} {d.year} {d:%H:%M}"


def epoch_day(seconds, lang: str) -> str:
    """A TradingView date (seconds since 1970, UTC) as a day."""
    return day(datetime.fromtimestamp(seconds, timezone.utc).date(), lang) if seconds is not None else "n/a"
