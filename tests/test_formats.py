from decimal import Decimal

from investment_buddy.web import formats


def test_numbers_are_written_in_the_language_of_the_page():
    assert formats.nfmt("en", "%.2f", Decimal("3501.7")) == "3,501.70"
    assert formats.nfmt("fr", "%.2f", Decimal("3501.7")) == "3 501,70"
    assert formats.nfmt("fr", "%+.1f %%", -12.34) == "-12,3 %" and formats.nfmt("en", "%+.1f %%", 0.5) == "+0.5 %"
    assert formats.nfmt("fr", "%+d / %.0f", 3, "1234.6") == "+3 / 1 235"
    assert formats.nfmt("fr", "%.2f", None) == "n/a"


def test_quantities_keep_four_decimals_and_drop_trailing_zeros():
    assert formats.qty(Decimal("0.4776119402"), "fr") == "0,4776" and formats.qty(Decimal("2.000000"), "en") == "2"
    assert formats.qty("1234.5", "en") == "1,234.5" and formats.qty(None, "fr") == "n/a"


def test_days_and_times_in_the_language_of_the_page():
    assert formats.day("2026-11-27", "fr") == "27 nov. 2026" and formats.day("2026-05-03", "en") == "3 May 2026"
    assert formats.day("not a date", "fr") == "not a date" and formats.day(None, "fr") == ""
    assert formats.local("2026-11-27T10:34:56+00:00", "fr").startswith(("27 nov. 2026", "28 nov. 2026"))  # the clock of this machine
    assert formats.epoch_day(1764201600, "en") == "27 Nov 2025"
