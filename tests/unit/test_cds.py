from datetime import date

import pytest

from cdspoly.model import cds

T = 370 / 365


@pytest.mark.parametrize("bp, recovery, pd", [(100, 0.4, 0.01675), (2123, 0.2, 0.23586), (2123, 0.4, 0.30140), (2123, 0.6, 0.41610)])
def test_spread_to_default_odds(bp, recovery, pd):
    assert cds.pd_from_hazard(cds.hazard_from_spread(bp / 1e4, recovery), T) == pytest.approx(pd, abs=1e-4)


@pytest.mark.parametrize("traded, points", [
    (date(2026, 12, 18), 1.25),             # 90 days including the trade date: 20 Sep to 18 Dec
    (date(2026, 12, 20), 5 / 360),          # a new period starts on the 20th
    (date(2026, 1, 5), 17 * 5 / 360)])      # period began in the previous year
def test_accrued_interest_on_a_5_percent_coupon(traded, points):
    assert cds.accrued(0.05, traded) * 100 == pytest.approx(points, abs=1e-9)


def test_a_cds_at_its_coupon_needs_no_upfront():
    hazard = cds.hazard_from_upfront(0.0, coupon=0.05, years=5, recovery=0.4, rate=0.04)
    assert hazard == pytest.approx(0.05 / 0.6, abs=1e-6)


def test_upfront_gives_back_a_spread_reported_on_the_same_day():
    # American Airlines, 16 Dec 2026: one venue reported 455 bp and another a 2.9167-point payment on the same 5-year, 5% contract.
    traded, years = date(2026, 12, 16), (date(2031, 12, 20) - date(2026, 12, 16)).days / 365
    clean = cds.accrued(0.05, traded) - 0.029167        # seller pays, so the clean value is accrued less cash
    hazard = cds.hazard_from_upfront(clean, 0.05, years, recovery=0.4, rate=0.04)
    assert hazard * 0.6 * 1e4 == pytest.approx(455, abs=3)


def test_higher_recovery_means_higher_default_odds_for_the_same_upfront():
    fit = lambda r: cds.hazard_from_upfront(0.19, 0.05, 5, r, 0.04)
    assert fit(0.2) < fit(0.4) < fit(0.6)


def test_an_89_point_upfront_is_impossible_at_40_percent_recovery():
    with pytest.raises(cds.RecoveryImpossible):
        cds.hazard_from_upfront(0.89, 0.05, 5, recovery=0.4, rate=0.04)


def test_an_89_point_upfront_can_be_priced_at_zero_recovery():
    assert cds.pd_from_hazard(cds.hazard_from_upfront(0.89, 0.05, 5, recovery=0.0, rate=0.04), 5) > 0.7


def test_receiving_more_than_the_whole_coupon_stream_is_not_a_price():
    with pytest.raises(cds.NoSuchSpread):
        cds.hazard_from_upfront(-0.06, 0.01, 5, recovery=0.4, rate=0.04)     # 1% a year for 5 years is worth under 5 points
