import pandas as pd
from test_screening import NOW, stock

from investment_buddy import config, screening
from investment_buddy.web import explain

# the keys the Screening page asks for by name (the others come from the profiles of config.yaml)
PAGE_KEYS = ["countries", "region", "excluded_sectors", "excluded_exchanges", "market_cap_min", "max_fundamentals_age_days", "gates",
             "on_missing", "min_peer_group", "peer_scope", "components", "weight", "higher_is_better", "valuation_cap", "flags", "score",
             "rank", "watch", "results_age", "market_cap_basic", "capture", "in_ig", "only_in_ig", "ttm", "etf_match", "etf_asset_class", "etf_aum", "etf_fee", "etf_dividend", "etf_countries", "etf_score", *screening.PERF_COLUMNS]


def test_both_languages_have_the_same_keys_and_every_entry_is_complete():
    en, fr = explain.entries("en"), explain.entries("fr")
    assert en.keys() == fr.keys(), (en.keys() ^ fr.keys())
    for entries in (en, fr):
        assert all(e["title"] and e["short"] and e["example"] for e in entries.values()), [k for k, e in entries.items() if not (e["title"] and e["short"] and e["example"])]


def test_every_figure_the_profiles_use_is_explained():
    """Adding a metric, a gate or a profile to config.yaml without writing its explanation fails here."""
    cfg = config.get().screening
    profiles = {"default": cfg.profile, **cfg.presets}
    needed = set(PAGE_KEYS) | set(screening.DERIVED) | {f"profile_{n}" for n in profiles}
    for p in profiles.values():
        needed |= {g.field for g in p.gates} | {f.field for f in p.flags} | {p.valuation.field}
        needed |= {m.field for c in p.components.values() for m in c.metrics} | {f"theme_{n}" for n in p.components}
    missing = sorted(k for k in needed if explain.entries("en").get(k) is None)
    assert not missing, missing


def test_every_rejection_label_has_an_explanation():
    p = screening.default_profile().model_copy(update={"min_peer_group": 1, "countries": ["United States"]})
    p = p.model_copy(update={"valuation": p.valuation.model_copy(update={"max_percentile": 0.5})})
    df = pd.DataFrame([
        stock("GOOD", 2), stock("DEAR", 1, enterprise_value_to_ebit_ttm=99), stock("WORLD", country="France"), stock("BANK", sector="Finance"),
        stock("PENNY", exchange="OTC"), stock("TINY", market_cap_basic=1e8), stock("STALE", earnings_release_date=NOW.timestamp() - 400 * 86400),
        stock("NODATE", earnings_release_date=None), stock("NOCAP", market_cap_basic=None), stock("NOROIC", return_on_invested_capital_fq=None),
        stock("LOSS", operating_margin_ttm=-3), stock("NODATA", net_income_ttm=None)])
    labels = [label for label, _ in screening.reason_counts(screening.evaluate(df, p, NOW))]
    assert len(labels) >= 11, labels  # the cases above all happened
    assert all(explain.reason(label) for label in labels), [label for label in labels if not explain.reason(label)]
    assert "must be >" in explain.reason("operating_margin_ttm not > 0") and "Operating margin" in explain.reason("operating_margin_ttm not > 0")


def test_rejection_labels_are_written_in_the_language_of_the_page():
    from investment_buddy.web import i18n
    text = "altman_z_score_ttm not > 1.8 (0.9); missing aum; not enough data for growth; market cap below the minimum"
    assert explain.reason_label(text).startswith("Altman Z score not > 1.8 (0.9); missing aum;")  # English: the field gets its plain title, the rest is the source text
    token = i18n.lang.set("fr")
    try:
        fr = explain.reason_label(text)
    finally:
        i18n.lang.reset(token)
    assert "Altman" in fr and "pas > 1,8 (0,9)" in fr and "encours manquant" in fr and "pas assez de données pour" in fr and "capitalisation sous le minimum" in fr


def test_a_field_without_a_glossary_entry_takes_the_label_of_its_column():
    assert explain.field_title("gross_margin_ttm") == "Gross margin" and explain.field_title("no_such_field") == "no_such_field"


def test_a_reached_condition_names_its_field_by_its_plain_title():
    assert explain.condition_label("gross_margin_ttm >= 40") == "Gross margin >= 40" and explain.condition_label("a manual condition") == "a manual condition"
