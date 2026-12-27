"""Past gaps between Polymarket and CDS, rebuilt from public history with only what was known on each day.

Polymarket's history is the middle of bid and ask, without either of them, so in a market nobody trades it can be far from anyone's opinion.
The last trade and the number of trades are kept next to it for that reason. Ratings and bond spreads typed in by hand are not used.
"""
import json
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from statistics import median

from .http import SourceUnavailable
from .log import method_id
from .model import fallback
from .model.grade import estimate, select
from .pipeline import load_config
from .registry import load_registry
from .report.gaps import build
from .sources import dtcc, polymarket, rates
from .sources.polymarket import EASTERN, MarketError
from .store import History

HOUR = time(21, tzinfo=timezone.utc)        # 16:00 or 17:00 in New York, near the live log's time
BLOCK = 60                                  # days worked on at once, to limit memory


@dataclass(frozen=True)
class _Market:
    slug: str
    entry: object
    prices: list                            # (time, middle price), oldest first
    fills: list                             # (time, price of YES), oldest first

    @property
    def first(self):
        return self.prices[0][0].date()

    def open_on(self, day):
        return self.first <= day < self.entry.cutoff


def _price(m, asof):
    """The market at HOUR: the latest price of the 24 hours before, the last trade, and how many trades those hours had."""
    moment = datetime.combine(asof, HOUR)
    recent = lambda series: [x for x in series if moment - timedelta(days=1) < x[0] <= moment]
    when, mid = max(recent(m.prices), default=(None, None))
    traded, last = next((f for f in reversed(m.fills) if f[0] <= moment), (None, None))
    return dict(mid=mid, mid_time=when and when.isoformat(), last_trade=last, last_trade_time=traded and traded.isoformat(), trades_24h=len(recent(m.fills)),
                market_day=(asof - m.first).days)


def _credit(trades, cutoff, asof, tbill, config):
    """The same steps as a live report, and why there are no odds when there are none."""
    years, base = (cutoff - asof).days / 365, config.base
    est = estimate(select(trades, cutoff, asof, config.limits), years, config.recoveries, tbill, base)
    found = dict(tbill=tbill, odds=None, odds_by_recovery=None, spread=None, grade=None, dated=None, flags=None, trade_ids=None)
    method = fallback.cds_method(est)
    if method is None:
        return found, f"no usable CDS trade in the {config.limits.oldest_days} days before"
    found |= dict(odds=method.odds.get(base), odds_by_recovery=json.dumps(method.odds), spread=method.spread, grade=method.grade, dated=method.dated.isoformat(),
                  flags=",".join(method.flags), trade_ids=json.dumps([t.id for t in est.selection.trades]))
    if not method.settled:
        return found, "the CDS trades do not show who paid the upfront, so two sets of odds are possible"
    return found, None if found["odds"] is not None else f"the CDS price rules out {base:.0%} recovery"


def _read_markets(raw, registry):
    markets, failures = [], []
    for slug, entry in registry.items():
        if not entry.company.us:
            continue
        try:
            market = polymarket.find_market(lambda url, name: raw.get("polymarket", name, url, starts=polymarket.JSON), slug)
            prices = polymarket.price_history(raw, market)
            if prices:
                markets.append(_Market(slug, entry, prices, polymarket.trade_history(raw, market)))
            else:
                failures.append(f"{slug}: Polymarket has no price history")
        except (MarketError, SourceUnavailable) as problem:
            failures.append(f"{slug}: {problem}")
    return markets, failures


def _days(raw, markets, today, config):
    """One row per market per day, from its first price to yesterday."""
    body, _ = raw.get("fred", "DGS1.csv", rates.URL.format("DGS1"), starts=b"observation_date")
    oldest, start = config.limits.oldest_days, min(m.first for m in markets)
    while start < today:
        span = [start + timedelta(days=n) for n in range(min(BLOCK, (today - start).days))]
        start = span[-1] + timedelta(days=1)
        active = [m for m in markets if any(m.open_on(day) for day in span)]
        if not active:
            continue
        print(f"  {span[0]:%d %b %Y} to {span[-1]:%d %b %Y}", flush=True)
        files = dtcc.published(raw, [span[0] - timedelta(days=n) for n in range(oldest, 0, -1)] + span[:-1], dtcc.COLUMNS)
        absent = {day for day, rows, _ in files if rows is None}
        rows = dtcc.relevant([(day, r) for day, found, _ in files if found for r in found], {m.entry.company.key: m.entry.company for m in active}.values())
        for asof in span:
            since = asof - timedelta(days=oldest)
            reports = dtcc.latest_versions([r for day, r in rows if since <= day < asof])
            shared, tbill, trades = dtcc.shared_payments(reports), rates.latest_yield(body, asof - timedelta(days=1))[0], {}
            for m in (m for m in active if m.open_on(asof)):
                company = m.entry.company
                if company.key not in trades:
                    trades[company.key] = dtcc.settle_signs(dtcc.company_trades(reports, company, asof, tbill, shared))
                price, (credit, reason) = _price(m, asof), _credit(trades[company.key], m.entry.cutoff, asof, tbill, config)
                missing = [r for r in (None if price["mid"] is not None else "no Polymarket price in the 24 hours before", reason) if r]
                yield dict(asof=asof.isoformat(), market_slug=m.slug, company=company.key, kind=m.entry.kind, cutoff=m.entry.cutoff.isoformat(), confirmed=int(m.entry.confirmed),
                           **price, **credit, dtcc_days_missing=sum(since <= day < asof for day in absent), missing="; ".join(missing) or None)


def summarise(rows):
    """Per market: days, days with both sides, those with a trade in the 24 hours before, and the middle gap on the latter two."""
    found = {}
    for r in rows:
        found.setdefault(r["market_slug"], []).append(r)
    gap = lambda rs: median(r["odds"] - r["mid"] for r in rs) if rs else None
    lines = []
    for slug, days in found.items():
        both = [r for r in days if r["mid"] is not None and r["odds"] is not None]
        traded = [r for r in both if r["trades_24h"]]
        lines.append(dict(market=slug, first=days[0]["asof"], days=len(days), both=len(both), traded=len(traded), gap=gap(both), gap_traded=gap(traded)))
    return lines


def rebuild(home, raw, clock):
    """Rebuild every US market in the registry. Returns 0, or 1 if a market could not be read."""
    registry, config, now = load_registry(home / "registry.yaml"), load_config(home / "config.yaml"), clock()
    print("Reading Polymarket's history")
    markets, failures = _read_markets(raw, registry)
    rows = []
    if markets:
        print("Working out the CDS odds of each day")
        rows = list(_days(raw, markets, now.astimezone(EASTERN).date(), config))
    if rows:
        stamp = dict(method=method_id(home), rebuilt_at=now.isoformat())
        History(home / "data" / "cdspoly.sqlite").save_rebuilt([r | stamp for r in rows])
        lines, points = summarise(rows), lambda x: "" if x is None else f"{x * 100:+.1f}"
        print(f"\n{'Market':<62}{'Days':>6}{'Both':>6}{'Traded':>8}{'Gap':>8}{'Gap, traded':>13}")
        for l in lines:
            print(f"{l['market'][:60]:<62}{l['days']:>6}{l['both']:>6}{l['traded']:>8}{points(l['gap']):>8}{points(l['gap_traded']):>13}")
        print("Both: days with a Polymarket price and CDS odds. Traded: those with a trade in the 24 hours before."
              "\nGap: CDS odds minus Polymarket, middle value, in percentage points.")
        path = home / "reports" / now.astimezone(EASTERN).date().isoformat() / "past_gaps.xlsx"
        try:
            build(rows, lines, path)
            print(f"\nWorkbook: {path}")
        except PermissionError:
            failures.append(f"could not write {path}. Close it in Excel and run again")
    for problem in failures:
        print(f"Failed: {problem}")
    return 1 if failures else 0
