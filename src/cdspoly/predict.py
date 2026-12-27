"""Does the gap between CDS and Polymarket say where Polymarket goes next? A first, exploratory test on the rebuilt days.

The rules are in section 8 of PROJECT_BRIEF.md and were fixed before any result was seen. Change them there first.
"""
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import mean, stdev

import numpy as np

from .report.gaps import build_test
from .sources.polymarket import EASTERN
from .store import History

HORIZONS = (5, 20)
OWN_SLOPE = 15          # days a company needs for a slope of its own
GROUPS = 3              # fewer companies or months than this give no range
LEFT_OUT = 3            # the companies with the most days are left out one at a time
T = (12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086,
     2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042)       # two-sided 95%, 1 to 30 degrees of freedom; the last serves for more

_t = lambda freedom: T[min(freedom, len(T)) - 1]


@dataclass(frozen=True)
class Move:
    """What Polymarket did in the days after one market-day."""
    asof: date
    market: str
    company: str
    price: float
    odds: float
    later: float
    change: float
    traded: bool
    traded_later: bool

    @property
    def gap(self):
        return self.odds - self.price


@dataclass(frozen=True)
class Fit:
    slope: float | None
    days: int
    companies: int
    periods: int
    error: float | None = None
    low: float | None = None
    high: float | None = None
    grouped_by: str | None = None


@dataclass(frozen=True)
class Result:
    ahead: int
    main: list              # the moves of the main test
    tests: dict             # name: Fit, the main test first
    alone: dict             # company: Fit
    answer: str


def moves(rows, h, wait=0, timeless=False):
    """Market-days with both sides and a price h days later. `wait` counts the move from later days; `timeless` takes out what time passing alone does."""
    priced = {(r["market_slug"], date.fromisoformat(r["asof"])): r for r in rows if r["mid"] is not None}
    found = []
    for (market, asof), r in sorted(priced.items()):
        first, last = priced.get((market, asof + timedelta(days=wait))), priced.get((market, asof + timedelta(days=wait + h)))
        if r["odds"] is None or r["last_trade"] is None or first is None or last is None:       # before its first trade a market shows a placeholder
            continue
        start = first["mid"]
        if timeless:
            left = (date.fromisoformat(r["cutoff"]) - asof).days - wait
            start = 1 - (1 - start) ** ((left - h) / left)
        found.append(Move(asof, market, r["company"], r["mid"], r["odds"], last["mid"], last["mid"] - start, r["trades_24h"] > 0, last["trades_24h"] > 0))
    return found


def separate_periods(found, h):
    """Days at least h apart within a company: the most that could be independent of each other."""
    count, last = 0, {}
    for asof, company in sorted({(m.asof, m.company) for m in found}):
        if company not in last or (asof - last[company]).days >= h:
            count, last[company] = count + 1, asof
    return count


def spread_error(x, left, groups):
    """Standard error of the second coefficient when days of one group move together (cluster-robust, small-sample corrected)."""
    x, left, groups = np.asarray(x, float), np.asarray(left, float), np.asarray(groups)
    names, (n, k) = np.unique(groups), x.shape
    bread = np.linalg.inv(x.T @ x)
    scores = np.array([x[groups == g].T @ left[groups == g] for g in names])
    g = len(names)
    return float(((bread @ scores.T @ scores @ bread)[1, 1] * g / (g - 1) * (n - 1) / (n - k)) ** 0.5)


def fit(found, h, apart=False):
    """Slope of the move on the gap, or with `apart` on the CDS odds next to today's price."""
    size = dict(days=len(found), companies=len({m.company for m in found}), periods=separate_periods(found, h))
    x = np.array([[1, m.odds, m.price] if apart else [1, m.gap] for m in found], float)
    if not len(x) or len(x) <= x.shape[1] or np.linalg.matrix_rank(x) < x.shape[1]:
        return Fit(None, **size)
    y = np.array([m.change for m in found])
    beta = np.linalg.lstsq(x, y, rcond=None)[0]
    slope, ranges = float(beta[1]), []
    for name, groups in (("company", [m.company for m in found]), ("month", [f"{m.asof:%Y-%m}" for m in found])):
        count = len(set(groups))
        if count < GROUPS:
            return Fit(slope, **size)
        error = spread_error(x, y - x @ beta, groups)
        ranges.append((_t(count - 1) * error, error, name))
    width, error, name = max(ranges)
    return Fit(slope, **size, error=error, low=slope - width, high=slope + width, grouped_by=name)


def average(fits):
    """Each company counting the same, however many days it has."""
    slopes, size = [f.slope for f in fits], dict(days=sum(f.days for f in fits), companies=len(fits), periods=sum(f.periods for f in fits))
    if len(slopes) < GROUPS:
        return Fit(mean(slopes) if slopes else None, **size)
    middle, error = mean(slopes), stdev(slopes) / len(slopes) ** 0.5
    width = _t(len(slopes) - 1) * error
    return Fit(middle, **size, error=error, low=middle - width, high=middle + width, grouped_by="company")


def answer(main, checks):
    if main.low is None:
        return "NOT SHOWN: too few companies or months for a range"
    if main.high < 0:
        return "AWAY FROM CDS: the 95% range of the main test is below zero"
    if main.low <= 0:
        return "NOT SHOWN: the 95% range of the main test includes zero"
    failed = [name for name, f in checks.items() if f.low is None or f.low <= 0]
    return f"NOT SHOWN: the main test is above zero, but these checks fail: {'; '.join(failed)}" if failed else "SHOWN: the 95% range is above zero in the main test and every check"


def horizon(rows, h):
    traded = lambda found: [m for m in found if m.traded]
    every = moves(rows, h)
    main, waited = traded(every), traded(moves(rows, h, wait=1))
    counts = Counter(m.company for m in main)
    alone = {c: fit([m for m in main if m.company == c], h) for c, n in counts.most_common() if n >= OWN_SLOPE}
    checks = {"A trade on the later day too": fit([m for m in main if m.traded_later], h),
              "The move from the next day": fit(waited, h),
              "CDS next to today's price": fit(waited, h, apart=True),
              "Time passing taken out": fit(traded(moves(rows, h, timeless=True)), h),
              "All days since the first trade": fit(every, h)}
    checks |= {f"Without {c}": fit([m for m in main if m.company != c], h) for c, _ in counts.most_common(LEFT_OUT)}
    checks["Each company counting the same"] = average([f for f in alone.values() if f.slope is not None])
    first = fit(main, h)
    return Result(h, main, {"Main test: days with a trade": first} | checks, alone, answer(first, checks))


def _line(name, f):
    number = lambda x: "-" if x is None else f"{x:+.2f}"
    span = "-" if f.low is None else f"{f.low:+.2f} to {f.high:+.2f}"
    return f"  {name:<34}{number(f.slope):>7}{'-' if f.error is None else f'{f.error:.2f}':>7}{span:>18}{f.days:>7}{f.companies:>11}{f.periods:>9}"


def _show(r):
    main, first = r.main, next(iter(r.tests.values()))
    print(f"\n{r.ahead} days ahead\n  {r.answer}")
    if not main:
        return
    top = Counter(m.company for m in main).most_common(LEFT_OUT)
    signs = Counter(0 if abs(m.change) < 1e-9 or abs(m.gap) < 1e-9 else 1 if m.change * m.gap > 0 else -1 for m in main)
    print(f"  Sample: {first.days} days, {first.companies} companies, {first.periods} separate {r.ahead}-day periods. "
          f"{', '.join(c for c, _ in top)}: {sum(n for _, n in top) / len(main):.0%} of the days."
          f"\n  Polymarket moved towards CDS on {signs[1]} days, away on {signs[-1]}, not at all on {signs[0]}."
          f"\n  {'':<34}{'Slope':>7}{'Error':>7}{'95% range':>18}{'Days':>7}{'Companies':>11}{'Periods':>9}")
    for name, f in r.tests.items():
        print(_line(name, f))
    for company, f in r.alone.items():
        print(_line(f"Only {company}", f))


def predict(home, clock):
    """Run the test on the table `rebuilt`. Nothing is fetched and nothing in the database changes."""
    rows = History(home / "data" / "cdspoly.sqlite").rebuilt()
    if not rows:
        print("There are no rebuilt days yet. Run cdspoly rebuild first.")
        return 1
    results = [horizon(rows, h) for h in HORIZONS]
    print("Does the gap say where Polymarket goes next? Exploratory; the rules are in section 8 of PROJECT_BRIEF.md."
          "\nSlope: points Polymarket moved towards CDS for each point of gap (CDS odds minus Polymarket).")
    for r in results:
        _show(r)
    waiting = len({r["market_slug"] for r in rows if not r["confirmed"]})
    print(f"\nRebuilt {rows[0]['rebuilt_at'][:10]}, {rows[0]['asof']} to {rows[-1]['asof']}. {waiting} of {len({r['market_slug'] for r in rows})} markets are not confirmed in registry.yaml."
          "\nOnly markets now in registry.yaml are covered. Markets that ended before it was made are missing.")
    path = home / "reports" / clock().astimezone(EASTERN).date().isoformat() / "gap_test.xlsx"
    try:
        build_test(results, path)
    except PermissionError:
        print(f"\nCould not write {path}. Close it in Excel and run again")
        return 1
    print(f"\nWorkbook: {path}")
    return 0
