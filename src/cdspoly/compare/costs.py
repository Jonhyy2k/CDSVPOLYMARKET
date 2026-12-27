"""What a share costs and what it must beat. All prices are dollars per share paying $1."""
import math


def share_cost(price, fee_rate):
    return price + fee_rate * price * (1 - price)


def growth(tbill_yield, years):
    return (1 + tbill_yield) ** years


def max_yes_odds(cost, growth):
    """Highest true odds of YES at which buying NO still matches a T-bill."""
    return 1 - cost * growth


def excess(win_probability, cost, growth):
    """Expected return over a T-bill, per dollar spent."""
    return win_probability / cost - growth


def holding_reward(rate, years, middle):
    """Dollars a share earns in Polymarket's holding rewards, which are paid on its middle price, if that price stays where it is."""
    return rate * years * middle


def break_even_spread(cost, growth, years, recovery):
    """CDS spread at which the NO edge disappears. None if NO loses to a T-bill at any spread."""
    if cost * growth >= 1:
        return None
    return -math.log(cost * growth) * (1 - recovery) / years
