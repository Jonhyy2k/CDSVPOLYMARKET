import pytest
from books import JETBLUE_ASKS, JETBLUE_BIDS, SOUTHWEST_ASKS, SOUTHWEST_BIDS

from cdspoly.compare import depth

FEE = 0.05


@pytest.mark.parametrize("bids, usd, average", [
    (SOUTHWEST_BIDS, 100, 0.90450), (SOUTHWEST_BIDS, 500, 0.90484), (SOUTHWEST_BIDS, 1000, 0.90740),
    (JETBLUE_BIDS, 100, 0.82738), (JETBLUE_BIDS, 500, 0.82738), (JETBLUE_BIDS, 1000, 0.84818)])
def test_average_cost_of_buying_no_down_the_book(bids, usd, average):
    fill = depth.buy(depth.opposite(bids), usd, FEE)
    assert fill.average_cost == pytest.approx(average, abs=1e-4)
    assert fill.filled == pytest.approx(1.0)


def test_book_order_does_not_matter():
    shuffled = SOUTHWEST_BIDS[7:] + SOUTHWEST_BIDS[:7]
    assert depth.buy(depth.opposite(shuffled), 500, FEE).average_cost == pytest.approx(0.90484, abs=1e-4)


def test_order_larger_than_the_book_reports_the_share_filled():
    fill = depth.buy([(0.5, 100.0)], usd=100, fee_rate=0.0)
    assert (fill.spent, fill.shares, fill.filled) == (50.0, 100.0, 0.5)


def test_empty_side_fills_nothing_and_has_no_average_cost():
    fill = depth.buy([], usd=100, fee_rate=FEE)
    assert (fill.shares, fill.filled, fill.average_cost) == (0, 0, None)


def test_southwest_capacity_at_a_100bp_spread():
    assert depth.capacity(depth.opposite(SOUTHWEST_BIDS), win_probability=1 - 0.0167524, growth=1.0480549, fee_rate=FEE) == pytest.approx(1159.63, abs=0.05)


def test_capacity_is_zero_when_no_level_is_cheap_enough():
    assert depth.capacity([(0.99, 1000.0)], win_probability=0.98, growth=1.05, fee_rate=FEE) == 0


@pytest.mark.parametrize("bids, asks, loss", [(SOUTHWEST_BIDS, SOUTHWEST_ASKS, 10.24501), (JETBLUE_BIDS, JETBLUE_ASKS, 27.60219)])
def test_loss_from_buying_500_of_no_and_selling_straight_back(bids, asks, loss):
    result = depth.round_trip(buy_from=depth.opposite(bids), sell_to=depth.opposite(asks), usd=500, fee_rate=FEE)
    assert result.loss == pytest.approx(loss, abs=1e-3)
    assert result.unsold_shares == 0


def test_round_trip_reports_shares_nobody_would_buy_back():
    result = depth.round_trip(buy_from=[(0.5, 1000.0)], sell_to=[(0.4, 10.0)], usd=50, fee_rate=0.0)
    assert result.unsold_shares == pytest.approx(90)
    assert result.loss == pytest.approx(46)
