"""Interface language. English is the source text of the templates; French comes from fr.txt.

The choice is a cookie read by the server (like the theme, but the server renders the right language: no flash of English).
Templates are translated once per language when Jinja loads them, by replacing whole text nodes; text built in Python or inside a
template expression goes through tr(); the chart scripts get their own small dictionary.
"""
import re
from pathlib import Path
from contextvars import ContextVar
from functools import partial

from fastapi import Request
from fastapi.templating import Jinja2Templates
from jinja2 import FileSystemLoader

from investment_buddy import config
from investment_buddy.web import formats

LANGS = ("en", "fr")
FR_FILE = Path(__file__).with_name("fr.txt")


def _load() -> tuple[dict, dict, dict]:
    """The three sections of fr.txt: English line, then its French on the next line (indented with a tab)."""
    sections, current, key = {}, None, None
    for line in FR_FILE.read_text(encoding="utf-8").splitlines():
        if line.startswith("["):
            current, key = sections.setdefault(line.strip("[]"), {}), None
        elif line.startswith("	") and key is not None:
            current[key] = line[1:]
        elif line.strip() and not line.startswith("# "):
            key = line
    return sections["pages"], sections["strings"], sections["js"]


PAGES, STRINGS, JS = _load()
lang: ContextVar[str] = ContextVar("lang", default="en")  # set per request by the middleware of app.py


def pick(request: Request) -> str:
    """The cookie if it holds a known language, else the browser's language (French or English)."""
    chosen = request.cookies.get(config.get().web.language_cookie)
    if chosen in LANGS:
        return chosen
    return "fr" if request.headers.get("accept-language", "").lower().startswith("fr") else "en"


def tr(text: str, **values) -> str:
    """The French of an exact English text (itself when it has no translation), then `{name}` filled from values."""
    if lang.get() == "fr":
        text = STRINGS.get(text) or PAGES.get(text, text)
    return text.format(**values) if values else text


def js_strings() -> dict:
    return JS if lang.get() == "fr" else {}


def _pattern(text: str) -> re.Pattern:
    """A text node (between two tags or two {% %} blocks) or an attribute value; any run of spaces in the key matches any whitespace."""
    body = r"\s+".join(re.escape(w) for w in text.split())
    node = rf"(?P<pre>>|%\}})(?P<l>\s*){body}(?P<r>\s*)(?=<|\{{%)"
    attr = rf"(?P<attr>(?:title|placeholder|aria-label)=\"){body}(?=\")"
    return re.compile(f"{node}|{attr}")


_RULES = [(_pattern(en), fr) for en, fr in PAGES.items()]


def translate(source: str) -> str:
    """The template source with every known English text node or attribute replaced by its French."""
    for pattern, fr in _RULES:
        source = pattern.sub(lambda m, fr=fr: m["attr"] + fr if m["attr"] else m["pre"] + m["l"] + fr + m["r"], source)
    return source


class _FrenchLoader(FileSystemLoader):
    def get_source(self, environment, template):
        source, filename, uptodate = super().get_source(environment, template)
        return translate(source), filename, uptodate


class Templates:
    """One Jinja environment per language; a response uses the language of the request being served."""

    def __init__(self, directory):
        self.by_lang = {code: Jinja2Templates(directory=directory) for code in LANGS}
        self.by_lang["fr"].env.loader = _FrenchLoader(directory)
        for code, t in self.by_lang.items():  # numbers and dates as the reader of each language writes them (formats.py)
            t.env.filters.update(local=partial(formats.local, lang=code), day=partial(formats.day, lang=code),
                                 epoch_date=partial(formats.epoch_day, lang=code), qty=partial(formats.qty, lang=code),
                                 plain=partial(formats.qty, lang=code))  # a figure with its own decimals, at most 4
            t.env.globals["nfmt"] = partial(formats.nfmt, code)
        self.set_global("_", tr)
        self.set_global("lang", lang.get)
        self.set_global("js_strings", js_strings)

    def set_global(self, name, value):
        for t in self.by_lang.values():
            t.env.globals[name] = value

    def TemplateResponse(self, request, name, context):
        return self.by_lang[lang.get()].TemplateResponse(request, name, context)
