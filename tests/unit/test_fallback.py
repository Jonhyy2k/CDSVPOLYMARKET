"""Methods used when there are no CDS trades. Expected odds are the workbook's: docs/Airline_Bankruptcy_Model.xlsx, sheets Inputs and Credit_PD."""
from datetime import date

import pytest

from cdspoly.manual import Bond, ManualError, Rating, load_manual
from cdspoly.model import fallback

ASOF, T = date(2026, 12, 26), 370 / 365
RATES = {"BBB": (0.0014, 0.0038), "BB": (0.0056, 0.0176), "B": (0.0293, 0.0693), "CCC": (0.2612, 0.3592)}
LEVELS = (0.2, 0.4, 0.6)
BOND = Bond(spread=0.2123, detail="2031 notes", date=date(2026, 12, 9), source="x", secured=False)
RATING = Rating(bucket="BB", detail="BB+", date=ASOF, source="x")


@pytest.mark.parametrize("bucket, odds", [("BBB", 0.00143288), ("BB", 0.00576438), ("B", 0.02984795), ("CCC", 0.26254247)])
def test_rating_history_between_one_and_two_years(bucket, odds):
    assert fallback.rating_odds(RATES[bucket], T) == pytest.approx(odds, abs=1e-8)


def test_rating_history_for_part_of_a_year_is_not_the_full_year_rate():
    assert fallback.rating_odds((0.19, 0.30), 0.5) == pytest.approx(0.1)          # 0.9 * 0.9 = 0.81


def test_rating_history_past_two_years_is_missing_not_extended():
    assert fallback.rating_odds(RATES["BB"], 2.01) is None


def test_own_bond_spread_gives_grade_b_odds_at_each_recovery():
    method = fallback.bond_method(BOND, ASOF, T, LEVELS, oldest_days=90)
    assert method.grade == "B"
    assert [method.odds[r] for r in LEVELS] == pytest.approx([0.23586, 0.30140, 0.41610], abs=1e-4)


def test_a_secured_bond_gives_the_same_odds_at_grade_c_with_a_flag():
    from dataclasses import replace
    plain, secured = (fallback.bond_method(replace(BOND, secured=s), ASOF, T, LEVELS, oldest_days=90) for s in (False, True))
    assert secured.odds == plain.odds
    assert (plain.grade, plain.flags, secured.grade, secured.flags) == ("B", (), "C", ("SECURED_BOND",))


@pytest.mark.parametrize("days, usable", [(89, True), (90, False)])
def test_a_bond_spread_must_be_under_90_days_old(days, usable):
    from dataclasses import replace
    from datetime import timedelta
    old = replace(BOND, date=ASOF - timedelta(days=days))
    assert (fallback.bond_method(old, ASOF, T, LEVELS, oldest_days=90) is not None) is usable


def test_index_spread_for_the_rating_is_grade_c():
    method = fallback.index_method(RATING, 0.0208, date(2026, 12, 23), T, LEVELS)
    assert (method.grade, method.odds[0.4]) == ("C", pytest.approx(0.03453126, abs=1e-8))


def test_rating_history_is_grade_c_and_does_not_depend_on_recovery():
    method = fallback.rating_method(RATING, RATES, T, LEVELS)
    assert method.grade == "C"
    assert [method.odds[r] for r in LEVELS] == pytest.approx([0.00576438] * 3, abs=1e-8)


def test_a_rating_without_a_default_rate_gives_no_method():
    assert fallback.rating_method(Rating("A", "A-", ASOF, "x"), RATES, T, LEVELS) is None


# ---------- the file ----------
def manual(tmp_path, text):
    (tmp_path / "manual_inputs.yaml").write_text(text, encoding="utf-8")
    return load_manual(tmp_path / "manual_inputs.yaml", {"jetblue"})


def test_reads_a_rating_and_a_bond(tmp_path):
    found = manual(tmp_path, "jetblue:\n  rating: {bucket: CCC, detail: CCC+, date: 2026-12-26, source: s}\n  bond: {spread_bp: 2123, detail: d, date: 2026-12-09, source: s, secured: true}\n")
    assert found["jetblue"].bond == Bond(0.2123, "d", date(2026, 12, 9), "s", True)
    assert found["jetblue"].rating.bucket == "CCC"


def test_no_file_means_no_manual_inputs(tmp_path):
    assert load_manual(tmp_path / "missing.yaml", set()) == {}


@pytest.mark.parametrize("line, reason", [
    ("jetblu:\n  rating: {bucket: CCC, detail: x, date: 2026-12-26, source: s}", "jetblu"),
    ("jetblue:\n  rating: {bucket: CCC+, detail: x, date: 2026-12-26, source: s}", "CCC+"),
    ("jetblue:\n  bond: {spread_bp: 2123, detail: x, date: 2026-12-26}", "source"),
    ("jetblue:\n  bond: {spread_bp: 2123, detail: x, date: December, source: s, secured: true}", "date"),
    ("jetblue:\n  bond: {spread_bp: 0.2123, detail: x, date: 2026-12-26, source: s, secured: true}", "basis points"),
    ("jetblue:\n  bond: {spread_bp: 2123, detail: x, date: 2026-12-26, source: s}", "secured"),
    ("jetblue:\n  bond: {spread_bp: 2123, detail: x, date: 2026-12-26, source: s, secured: maybe}", "secured")])
def test_mistakes_are_explained(tmp_path, line, reason):
    with pytest.raises(ManualError, match=reason.replace("+", r"\+")):
        manual(tmp_path, line + "\n")
