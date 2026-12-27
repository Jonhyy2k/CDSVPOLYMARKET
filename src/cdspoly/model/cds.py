"""CDS arithmetic with one flat hazard rate and one flat interest rate.

Rates, spreads, coupons and upfronts are fractions: 100 bp = 0.01, 5 points = 0.05.
"""
import math
from datetime import date


class RecoveryImpossible(ValueError):
    """The upfront is larger than the most a CDS can pay at this recovery rate."""


class NoSuchSpread(ValueError):
    """The seller would be paying away more than the whole coupon stream is worth."""


def pd_from_hazard(hazard, years):
    return 1 - math.exp(-hazard * years)


def hazard_from_spread(spread, recovery):
    return spread / (1 - recovery)


def accrued(coupon, traded):
    """Coupon built up since the last 20 March, June, September or December, trade date included (Act/360)."""
    dates = (date(year, month, 20) for year in (traded.year - 1, traded.year) for month in (3, 6, 9, 12))
    start = max(d for d in dates if d <= traded)
    return coupon * ((traded - start).days + 1) / 360


def clean_upfront(hazard, coupon, years, recovery, rate):
    """Value to the protection buyer of the contract itself, without accrued interest."""
    discount = rate + hazard
    annuity = (1 - math.exp(-discount * years)) / discount
    return ((1 - recovery) * hazard - coupon) * annuity


def hazard_from_upfront(clean, coupon, years, recovery, rate):
    """Hazard rate at which the contract is worth `clean`. Raises if none is."""
    if clean >= 1 - recovery:
        raise RecoveryImpossible(f"an upfront of {clean:.1%} needs recovery below {1 - clean:.1%}")
    low, high = 1e-9, 1.0
    if clean < clean_upfront(low, coupon, years, recovery, rate):
        raise NoSuchSpread(f"{-clean:.2%} is more than a {coupon:.0%} coupon over {years:.1f} years is worth")
    while clean_upfront(high, coupon, years, recovery, rate) < clean:
        high *= 2
        if high > 1e6:
            raise RecoveryImpossible(f"an upfront of {clean:.1%} cannot be reached at {recovery:.0%} recovery")
    for _ in range(100):
        middle = (low + high) / 2
        if clean_upfront(middle, coupon, years, recovery, rate) < clean:
            low = middle
        else:
            high = middle
    return (low + high) / 2
