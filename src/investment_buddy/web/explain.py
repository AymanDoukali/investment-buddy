"""Plain-language explanations of the screening filters, shown next to the controls of the Screening page.

They are written once, in docs/filters.md (English) and docs/filters.fr.md (French, same keys), and re-read when a file
changes: editing a text needs no code change. A key without an entry shows nothing (the page never fails on a missing text)."""

import re
from functools import lru_cache

from investment_buddy import config
from investment_buddy.web.i18n import lang, tr

DOCS = config.ROOT / "docs"
_ENTRY = re.compile(r"^### `([^`]+)` — (.+)$")
_EXAMPLE = re.compile(r"^(?:Example|Exemple) ?: ?(.*)$")
# the labels `screening.evaluate` gives to a rejection (those with a figure are matched by a pattern below)
_REASONS = {"country not included": "reason_country", "sector excluded": "reason_sector", "exchange excluded": "reason_exchange", "not on IG": "reason_not_on_ig",
            "not found on TradingView": "etf_match", "not an equity fund": "etf_asset_class", "AUM below the minimum": "etf_aum",
            "expense ratio above the maximum": "etf_fee",
            "missing market cap": "reason_missing_cap", "market cap below the minimum": "market_cap_min",
            "missing results date": "reason_missing_date", "results too old": "max_fundamentals_age_days",
            "valuation above the sector cap": "valuation_cap"}
_GATE = re.compile(r"^(\S+) not (>=|<=|>|<) (\S+)$")
_MISSING = re.compile(r"^missing (\S+)$")


def parse(text: str) -> dict[str, dict]:
    """{key: {title, short, example}} from the `### `key` — Title` entries of a filters file."""
    out, key = {}, None
    for line in text.splitlines():
        if m := _ENTRY.match(line):
            key = m[1]
            out[key] = {"title": m[2].strip(), "short": [], "example": ""}
        elif line.startswith("#"):
            key = None
        elif key and line.strip():
            if m := _EXAMPLE.match(line.strip()):
                out[key]["example"] = m[1]
            else:
                out[key]["short"].append(line.strip())
    return {k: {**v, "short": " ".join(v["short"])} for k, v in out.items()}


@lru_cache(maxsize=4)
def _read(name: str, mtime: float) -> dict[str, dict]:
    return parse((DOCS / name).read_text(encoding="utf-8"))


def entries(code: str) -> dict[str, dict]:
    path = DOCS / ("filters.fr.md" if code == "fr" else "filters.md")
    return _read(path.name, path.stat().st_mtime)


def explain(key: str) -> dict | None:
    """The entry of a key in the language of the request (English when the French file lacks it), or None."""
    try:
        return entries(lang.get()).get(key) or entries("en").get(key)
    except OSError:
        return None


def _short(key: str) -> str:
    e = explain(key)
    return e["short"] if e else ""


def field_title(field: str) -> str:
    """A capture field by its plain title: the glossary's, else the label of its table column, else the field itself."""
    if f := explain(field):
        return f["title"]
    from investment_buddy.web.table_columns import _STOCK  # here: table_columns imports this module
    label = next((r[1] for r in _STOCK if r[0] == field), None)
    return tr(label).removesuffix(" %") if label else field


def condition_label(text: str) -> str:
    """A reached condition written "field op value" (portfolio.py) with the plain title of its field; anything else as it is."""
    m = re.match(r"^(\w+) (>=|<=|>|<|=) (.+)$", text)
    return f"{field_title(m[1])} {m[2]} {m[3]}" if m else text


def reason_label(text: str) -> str:
    """The rejection labels and the warnings that screening.evaluate and etf.evaluate write ("a; b (detail)"), in the language of the page. A whole
    label that has a translation is used as it is; the ones that carry a field name (a gate, a missing figure) put its plain title in the sentence."""
    out = []
    for part in text.split("; "):
        label, sep, detail = part.partition(" (")
        if (whole := tr(part)) != part:
            out.append(whole)
            continue
        if m := _GATE.match(label):
            label = tr("{field} not {op} {value}", field=field_title(m[1]), op=m[2], value=m[3])
        elif m := _MISSING.match(label):
            label = tr("missing {field}", field=field_title(m[1]))
        elif label.startswith("not enough data for "):
            label = tr("not enough data for {name}", name=tr(label[20:].replace("_", " ").capitalize()).lower())
        elif m := re.match(r"^(\S+) unknown$", label):
            label = tr("{field} unknown", field=field_title(m[1]))
        else:
            label = tr(label)
        out.append(label + sep + detail)
    text = "; ".join(out)
    return re.sub(r"(?<=\d)\.(?=\d)", ",", text) if lang.get() == "fr" else text  # 1.8 is written 1,8 in French


def reason(label: str) -> str:
    """What a rejection label of the Screening page means, in a sentence ('' when unknown)."""
    if key := _REASONS.get(label):
        return _short(key)
    if label.startswith("not enough data for "):
        return _short("reason_not_enough_data")
    if m := _GATE.match(label):
        f = explain(m[1])
        rule = tr("{field} must be {op} {value}.", field=f["title"] if f else m[1], op=m[2], value=m[3])
        return f"{rule} {f['short'] if f else ''}".strip()
    if m := _MISSING.match(label):
        f = explain(m[1])
        return f"{_short('reason_missing_field')} ({f['title'] if f else m[1]})"
    return ""
