"""Every way of getting default odds, in one shape. CDS trades come first; the others are used only when there are none."""
from dataclasses import dataclass
from datetime import date

from . import cds


@dataclass(frozen=True)
class Method:
    name: str
    grade: str
    odds: dict                      # recovery -> odds, None where impossible; empty when the CDS sign is not settled
    spread: float | None
    dated: date
    detail: str
    source: str
    flags: tuple = ()
    settled: bool = True


def _from_spread(spread, years, levels):
    return {r: cds.pd_from_hazard(cds.hazard_from_spread(spread, r), years) for r in levels}


def cds_method(estimate):
    chosen = estimate.selection
    if not chosen.trades:
        return None
    return Method("CDS trades", chosen.grade, estimate.odds, estimate.spread, max(t.traded for t in chosen.trades), f"{len(chosen.trades)} trades",
                  "DTCC", tuple(chosen.flags), chosen.sign_settled)


def bond_method(bond, asof, years, levels, oldest_days):
    """The company's own bond spread, treated as if it were a CDS spread. None once it is too old. A secured bond cannot support a verdict."""
    if (asof - bond.date).days >= oldest_days:
        return None
    return Method("Own bond spread", "C" if bond.secured else "B", _from_spread(bond.spread, years, levels), bond.spread, bond.date, bond.detail, bond.source,
                  ("SECURED_BOND",) if bond.secured else ())


def index_method(rating, spread, day, years, levels):
    return Method("Index for its rating", "C", _from_spread(spread, years, levels), spread, day, f"{rating.bucket} index; rated {rating.detail}", "FRED")


def rating_odds(rates, years):
    """Share of companies with this rating that default within `years`. None past the two years the table covers."""
    one, two = rates
    if years <= 1:
        return 1 - (1 - one) ** years
    return one + (two - one) * (years - 1) if years <= 2 else None


def rating_method(rating, table, years, levels):
    odds = rating_odds(table[rating.bucket], years) if rating.bucket in table else None
    if odds is None:
        return None
    return Method("Rating history", "C", dict.fromkeys(levels, odds), None, rating.date, f"S&P average for {rating.bucket}; rated {rating.detail}", rating.source)
