import pytest

from cdspoly.compare import costs

T, FEE = 370 / 365, 0.05
close = lambda v: pytest.approx(v, abs=1e-4)


@pytest.mark.parametrize("price, cost", [(0.90, 0.90450), (0.82, 0.82738), (0.21, 0.21830)])
def test_share_cost_includes_the_taker_fee(price, cost):
    assert costs.share_cost(price, FEE) == close(cost)


def test_share_cost_is_the_price_when_the_market_charges_no_fee():
    assert costs.share_cost(0.80, 0.0) == 0.80


def test_tbill_growth():
    assert costs.growth(0.0474, T) == close(1.04806)


@pytest.mark.parametrize("cost, odds", [(0.90450, 0.05203), (0.82738, 0.13285)])
def test_highest_odds_at_which_no_matches_a_tbill(cost, odds):
    assert costs.max_yes_odds(cost, 1.04806) == close(odds)


def test_excess_return_on_no():
    assert costs.excess(win_probability=1 - 0.01675, cost=0.90450, growth=1.04806) == close(0.03900)


def test_spread_at_which_the_no_edge_ends():
    assert costs.break_even_spread(cost=0.90450, growth=1.048055, years=T, recovery=0.4) * 1e4 == pytest.approx(316.2, abs=0.1)


def test_no_break_even_spread_when_no_loses_to_a_tbill_even_with_zero_default_risk():
    assert costs.break_even_spread(cost=0.97, growth=1.048, years=T, recovery=0.4) is None


def test_holding_reward_is_paid_on_the_value_of_the_position_not_on_what_was_spent():
    # Polymarket's own example: $20,400 at 3.25% pays $0.075697 an hour (June 2026)
    assert costs.holding_reward(rate=0.0325, years=1 / 365 / 24, middle=20400) == pytest.approx(0.075684, abs=2e-5)
    assert costs.holding_reward(rate=0.05, years=T, middle=0.896) == close(0.04541)
