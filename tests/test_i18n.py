from pathlib import Path

from investment_buddy.web import i18n

TEMPLATES = Path(i18n.__file__).parent / "templates"


def test_every_page_translation_matches_a_template():
    """A key that matches nothing is a template text that was edited (its French silently stopped applying) or a typo."""
    sources = [p.read_text(encoding="utf-8") for p in TEMPLATES.glob("*.html")]
    dead = [en for en, _ in i18n.PAGES.items() if not any(i18n._pattern(en).search(s) for s in sources)]
    # words reached through _() (navigation, macros) have no text node of their own and live in PAGES for reuse
    dead = [en for en in dead if en not in i18n.STRINGS and not any(f'"{en}"' in s for s in sources)]
    assert not dead, dead


def test_translated_templates_still_compile():
    """The French source of every template must stay valid Jinja: a broken {{ }} in fr.txt fails here, not on the page."""
    fr = i18n.Templates(TEMPLATES).by_lang["fr"].env
    for p in TEMPLATES.glob("*.html"):
        fr.get_template(p.name)
