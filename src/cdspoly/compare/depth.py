"""Walking an order book. A level is (price, shares); levels may arrive in any order."""
from dataclasses import dataclass

from .costs import share_cost


@dataclass(frozen=True)
class Fill:
    spent: float
    shares: float
    filled: float               # share of the order that the book could absorb

    @property
    def average_cost(self):
        return self.spent / self.shares if self.shares else None


@dataclass(frozen=True)
class RoundTrip:
    loss: float
    unsold_shares: float


def opposite(levels):
    """YES bids seen as NO offers, or YES asks seen as NO bids: one YES plus one NO always pays $1."""
    return [(1 - price, shares) for price, shares in levels]


def buy(offers, usd, fee_rate):
    left, shares = usd, 0.0
    for price, size in sorted(offers):
        cost = share_cost(price, fee_rate)
        take = min(size, left / cost)
        shares += take
        left -= take * cost
        if take < size:
            break
    return Fill(spent=usd - left, shares=shares, filled=(usd - left) / usd)


def capacity(offers, win_probability, growth, fee_rate):
    """Dollars that can be spent on levels that still beat a T-bill."""
    limit = win_probability / growth
    return sum(cost * size for price, size in offers if (cost := share_cost(price, fee_rate)) < limit)


def round_trip(buy_from, sell_to, usd, fee_rate):
    """Buy for a dollar amount, then sell straight back into the bids, paying the fee both ways."""
    fill = buy(buy_from, usd, fee_rate)
    left, received = fill.shares, 0.0
    for price, size in sorted(sell_to, reverse=True):
        take = min(size, left)
        received += take * (price - fee_rate * price * (1 - price))
        left -= take
    return RoundTrip(loss=fill.spent - received, unsold_shares=left)
