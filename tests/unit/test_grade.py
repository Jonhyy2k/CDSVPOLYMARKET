from datetime import date, datetime, timedelta, timezone

import pytest

from cdspoly.model.grade import estimate, select
from cdspoly.types import CdsTrade

ASOF, CUTOFF = date(2026, 12, 26), date(2027, 12, 31)
FIVE_YEAR, NEAR = date(2031, 12, 20), date(2028, 6, 20)


def trade(days_ago=5, maturity=NEAR, spreads=(0.01,), clean=(), **more):
    when = datetime.combine(ASOF - timedelta(days=days_ago), datetime.min.time(), timezone.utc)
    return CdsTrade(id=f"{days_ago}-{maturity}-{spreads}", executed=when, maturity=maturity, coupon=0.05, notional="1,000,000", venue="BILT",
                    spreads=spreads, clean=clean, **more)


def pick(*trades):
    return select(list(trades), CUTOFF, ASOF)


def test_two_recent_trades_maturing_near_the_cutoff_earn_an_a():
    assert (pick(trade(3), trade(30)).grade, pick(trade(3), trade(30)).flags) == ("A", [])


@pytest.mark.parametrize("trades, flag", [
    ([trade(3)], "FEW_TRADES"),
    ([trade(31), trade(60)], "STALE"),
    ([trade(3, FIVE_YEAR), trade(4, FIVE_YEAR)], "TENOR_MISMATCH")])
def test_missing_an_a_test_caps_the_grade_at_b_and_says_why(trades, flag):
    selection = pick(*trades)
    assert selection.grade == "B"
    assert flag in selection.flags


@pytest.mark.parametrize("maturity, near", [(CUTOFF + timedelta(days=365), True), (CUTOFF + timedelta(days=366), False)])
def test_near_means_within_365_days_of_the_cutoff(maturity, near):
    assert ("TENOR_MISMATCH" not in pick(trade(1, maturity), trade(2, maturity)).flags) is near


def test_trades_over_90_days_old_are_not_evidence():
    selection = pick(trade(91), trade(120))
    assert (selection.grade, selection.trades) == (None, [])


def test_rejected_trades_are_never_used():
    assert pick(trade(1, rejected="cancelled"), trade(2, rejected="cancelled")).grade is None


def test_only_the_five_latest_trades_set_the_level():
    old = [trade(20 + i, spreads=(0.09,)) for i in range(5)]
    new = [trade(1 + i, spreads=(0.01,)) for i in range(5)]
    assert {t.spreads[0] for t in pick(*old, *new).trades} == {0.01}


def test_without_near_maturities_the_closest_one_traded_twice_is_used():
    lone, pair = date(2029, 6, 20), date(2030, 12, 20)
    selection = pick(trade(1, lone), trade(2, pair), trade(3, pair, (0.011,)), trade(4, FIVE_YEAR), trade(5, FIVE_YEAR, (0.012,)))
    assert {t.maturity for t in selection.trades} == {pair}


def test_one_trade_near_the_cutoff_does_not_outrank_two_at_a_longer_maturity():
    selection = pick(trade(60, NEAR, (0.0213,)), trade(3, FIVE_YEAR, (0.047,)), trade(4, FIVE_YEAR, (0.0472,)))
    assert {t.maturity for t in selection.trades} == {FIVE_YEAR}
    assert (selection.grade, selection.flags) == ("B", ["TENOR_MISMATCH"])


def test_two_older_trades_outrank_one_recent_trade():
    three_year = date(2029, 12, 20)
    selection = pick(trade(16, date(2030, 12, 20), (0.0070,)), trade(39, three_year, (0.0057,)), trade(39, three_year, (0.00571,)))
    assert {t.maturity for t in selection.trades} == {three_year}
    assert selection.flags == ["TENOR_MISMATCH", "STALE"]


def test_one_recent_and_one_older_trade_do_not_earn_an_a():
    selection = pick(trade(3), trade(45))
    assert (len(selection.trades), selection.grade, selection.flags) == (2, "B", ["STALE"])


def test_a_settled_trade_beats_an_unsettled_one_with_a_better_maturity():
    selection = pick(trade(1, NEAR, (0.01, 0.10)), trade(2, FIVE_YEAR, (0.02,)))
    assert selection.sign_settled
    assert selection.trades[0].maturity == FIVE_YEAR


def test_unsettled_trades_are_shown_but_marked():
    selection = pick(trade(1, NEAR, (0.01, 0.10)), trade(2, NEAR, (0.011, 0.11)))
    assert not selection.sign_settled
    assert "SIGN_UNSETTLED" in selection.flags


# ---------- odds ----------
T = 370 / 365


def odds(*trades, years=T):
    return estimate(pick(*trades), years, recoveries=(0.2, 0.4, 0.6), rate=0.04)


def test_odds_from_reported_spreads_match_the_brief():
    result = odds(trade(1, spreads=(0.2123,)), trade(2, spreads=(0.2123,)))
    assert [result.odds[r] for r in (0.2, 0.4, 0.6)] == pytest.approx([0.23586, 0.30140, 0.41610], abs=1e-4)


def test_the_median_trade_sets_the_odds():
    result = odds(trade(1, spreads=(0.01,)), trade(2, spreads=(0.0101,)), trade(3, spreads=(0.40,)))
    assert result.spread == 0.0101


def test_upfronts_are_refitted_at_each_recovery_level():
    # 19 points on a 5-year 5% CDS. Expected values come from adding up the contract day by day, not from the closed formula.
    # Keeping the 40%-recovery spread instead would give 0.261 at 60% recovery.
    result = odds(trade(1, FIVE_YEAR, (0.114,), (0.19,)), trade(1, FIVE_YEAR, (0.1141,), (0.19,)))
    assert [result.odds[r] for r in (0.2, 0.4, 0.6)] == pytest.approx([0.12672, 0.17523, 0.28856], abs=2e-4)


def test_impossible_recovery_is_none_and_the_lowest_possible_odds_are_given():
    result = odds(trade(1, spreads=(None,), clean=(0.70,)), trade(2, spreads=(None,), clean=(0.70,)))
    assert result.odds[0.4] is None and result.odds[0.6] is None
    assert result.odds[0.2] is not None
    assert result.floor < result.odds[0.2]
    assert result.max_recovery == pytest.approx(0.30)


def test_unsettled_trades_give_both_sets_of_odds():
    result = odds(trade(1, spreads=(0.01, 0.10)), trade(2, spreads=(0.01, 0.10)))
    assert result.odds == {}
    assert [o[0.4] for o in result.either] == pytest.approx([0.01675, 0.15545], abs=1e-4)
