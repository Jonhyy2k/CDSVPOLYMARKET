"""Which trades to use, how good they are, and the default odds they imply."""
import math
from dataclasses import dataclass, field
from statistics import median

from . import cds


@dataclass(frozen=True)
class Limits:
    recent_days: int = 30
    oldest_days: int = 90
    near_days: int = 365
    used: int = 5


@dataclass(frozen=True)
class Selection:
    grade: str | None
    trades: list
    flags: list
    sign_settled: bool = True


@dataclass(frozen=True)
class Estimate:
    selection: Selection
    spread: float | None = None             # median, as quoted; None if unsettled or above what 40% recovery allows
    odds: dict = field(default_factory=dict)        # recovery -> default odds, None where that recovery is impossible
    either: tuple = ()                      # the two sets of odds when no trade shows who paid, tighter first
    either_spreads: tuple = ()
    floor: float | None = None              # odds at zero recovery, the lowest this price allows
    max_recovery: float | None = None       # set when the base recovery is impossible


def select(trades, cutoff, asof, limits=Limits()):
    """Trades that set the level. Takes the first group with two trades: near the cut-off (recent, then older), then the closest
    other maturity (recent, then older). A lone trade is used only when no group has two."""
    usable = [t for t in trades if t.rejected is None and 0 <= (asof - t.traded).days <= limits.oldest_days]
    if not usable:
        return Selection(None, [], ["NO_CDS_TRADES"])
    settled = [t for t in usable if t.settled]
    pool = settled or usable
    distance = lambda maturity: abs((maturity - cutoff).days)
    recent = lambda ts: [t for t in ts if (asof - t.traded).days <= limits.recent_days]

    near = [t for t in pool if distance(t.maturity) <= limits.near_days]
    others = sorted({t.maturity for t in pool if distance(t.maturity) > limits.near_days}, key=distance)
    others = [[t for t in pool if t.maturity == m] for m in others]
    groups = [recent(near), near, *map(recent, others), *others]
    chosen = next((g for g in groups if len(g) >= 2), None) or next(g for g in groups if g)

    flags = []
    if distance(chosen[0].maturity) > limits.near_days:
        flags.append("TENOR_MISMATCH")
    if len(chosen) < 2:
        flags.append("FEW_TRADES")
    if len(recent(chosen)) < min(2, len(chosen)):
        flags.append("STALE")
    if not settled:
        flags.append("SIGN_UNSETTLED")
    chosen = sorted(chosen, key=lambda t: t.executed, reverse=True)[:limits.used]
    return Selection("B" if flags else "A", chosen, flags, bool(settled))


def _odds(trade, sign, years, recovery, rate):
    """Default odds by the contract cut-off, or infinity if the price is impossible at this recovery."""
    if not trade.clean:
        return cds.pd_from_hazard(cds.hazard_from_spread(trade.spreads[sign], recovery), years)
    try:
        hazard = cds.hazard_from_upfront(trade.clean[sign], trade.coupon, (trade.maturity - trade.traded).days / 365, recovery, rate)
    except cds.RecoveryImpossible:
        return math.inf
    return cds.pd_from_hazard(hazard, years)


def estimate(selection, years, recoveries, rate, base=0.4):
    """Median odds across the selected trades at each recovery level."""
    trades = selection.trades
    if not trades:
        return Estimate(selection)
    finite = lambda x: None if math.isinf(x) else x
    table = lambda sign: {r: finite(median(_odds(t, sign, years, r, rate) for t in trades)) for r in recoveries}
    spread = lambda sign: finite(median(math.inf if t.spreads[sign] is None else t.spreads[sign] for t in trades))
    if not selection.sign_settled:
        return Estimate(selection, either=(table(0), table(-1)), either_spreads=(spread(0), spread(-1)))
    odds = table(0)
    if odds.get(base) is not None:
        return Estimate(selection, spread=spread(0), odds=odds)
    return Estimate(selection, odds=odds, floor=median(_odds(t, 0, years, 0.0, rate) for t in trades),
                    max_recovery=1 - median(t.clean[0] for t in trades if t.clean))
