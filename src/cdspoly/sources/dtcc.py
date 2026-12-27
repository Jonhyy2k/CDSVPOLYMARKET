"""DTCC public single-name CDS trades: reading, corrections, rejections, and who paid each upfront.

Written from the published files. `kawaskijt/DTCC_CDS` was read to learn the format; no code comes from it.
"""
import csv
import io
import math
import re
import zipfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from statistics import median

from .. import names
from ..http import SourceUnavailable
from ..model import cds
from ..types import CdsTrade

URL = "https://pddata.dtcc.com/ppd/api/report/cumulative/sec/SEC_CUMULATIVE_CREDITS_{:%Y_%m_%d}.zip"
QUOTING_RECOVERY = 0.4                  # market convention for turning an upfront into a spread
STANDARD_COUPONS = (0.01, 0.05)
PLAUSIBLE_SPREAD = (0.0005, 0.5)
EVIDENCE_DAYS, EVIDENCE_YEARS = 30, 2   # how close another trade must be to settle a sign
CLOSE = math.log(1.5)
OWN_CODE = 0.9                          # share of a code's names that must be the company's before trades without a name count

_ID, _PARENT = "Dissemination Identifier", "Original Dissemination Identifier"
# The columns read below. Keeping only these makes a year of files fit in memory
COLUMNS = (_ID, _PARENT, "Action type", "Event type", "Event timestamp", "Execution Timestamp", "Expiration Date", "Underlying Asset Name", "UPI Underlier Name",
           "UPI FISN", "Underlier ID-Leg 1", "Notional amount-Leg 1", "Other payment amount", "Other payment type", "Package indicator", "Fixed rate-Leg 1",
           "Spread-Leg 1", "Spread notation-Leg 1", "Platform identifier")
# Bond descriptions that stand in for a company name
_BOND = re.compile(r"^(NT|SR|SUB|JR|GTD|BD|BOND|NOTES?|DEB|MTN|MEDIUM|SHORT|GLOBAL|FXD|FLTG|SECD|UNSECD|1ST|NO NAME|USD|EUR|GBP|[A-Z]{2}\w{9}\d$|(?=.*\d)[A-Z0-9]{8}\d$)| CDS ")


@dataclass(frozen=True)
class Report:
    first: dict
    latest: dict
    cancelled: bool


# ---------- records ----------
def read_zip(body, columns=None):
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        return [{c: r[c] for c in columns} if columns else r for name in z.namelist() for r in csv.DictReader(io.StringIO(z.read(name).decode("utf-8-sig")))]


def published(raw, days, columns=None):
    """(day, rows, source) for each day's file. Rows and source are None if DTCC has not published it."""
    def one(day):
        url = URL.format(day)
        try:
            body, source = raw.get("dtcc", url.rsplit("/", 1)[1], url, final=True, starts=b"PK")
        except SourceUnavailable as problem:
            if problem.status != 404:       # anything else is a fault, and thin evidence must not pass for a quiet market
                raise
            return day, None, None
        return day, read_zip(body, columns), source

    with ThreadPoolExecutor(4) as pool:
        return list(pool.map(one, days))


def load(raw, asof, days):
    """Rows from the last `days` daily files, their sources, and the days DTCC has not published."""
    results = published(raw, [asof - timedelta(days=n) for n in range(days, 0, -1)])
    rows = [r for _, found, _ in results if found for r in found]
    return rows, [s for _, _, s in results if s], [day for day, found, _ in results if found is None]


def latest_versions(rows):
    """Follow each new trade through its corrections. Later events on trades from before the window are dropped."""
    by_id = {r[_ID]: r for r in rows}

    def root(record):
        seen = {record[_ID]}
        while (parent := by_id.get(record[_PARENT])) and parent[_ID] not in seen:
            seen.add(parent[_ID])
            record = parent
        return record[_ID]

    chains = defaultdict(list)
    for r in rows:
        chains[root(r)].append(r)
    reports = []
    for first_id, chain in chains.items():
        first = by_id[first_id]
        if first["Action type"] != "NEWT":
            continue
        latest, cancelled = first, False
        for r in sorted(chain, key=lambda r: (r["Event timestamp"], int(r[_ID]))):
            if r["Action type"] == "EROR":
                cancelled = True
            elif r["Action type"] in ("CORR", "REVI"):
                latest, cancelled = r, False
        reports.append(Report(first, latest, cancelled))
    return reports


# ---------- names ----------
def _names(record):
    text = (record["Underlying Asset Name"], record["UPI Underlier Name"])
    return [re.sub(r"\s+", " ", t.replace(";", " ")).strip().upper() for t in text if t.strip()]


def _codes(record):
    """Six-character codes in a record: the CDS reference entity's, or the bond issuer's."""
    found = set()
    for text in record["Underlier ID-Leg 1"].split(";"):
        text = text.strip()
        if len(text) in (6, 9):
            found.add(text[:6])
        elif re.fullmatch(r"US\w{9}\d", text):
            found.add(text[2:8])
    return found


def _is_named(name, company):
    return names.short(name) in {names.short(n) for n in company.names} or any(re.search(p, name) for p in company.dtcc_names)


def company_codes(reports, company):
    """Codes that stand for this company, so that trades naming only a code or a bond are found too.

    A code counts when it is seen twice with the company's name, and at least OWN_CODE of its names begin like that name.
    """
    seen, own = defaultdict(Counter), set()
    for r in (report.latest for report in reports if _is_senior(report.latest)):
        for name in _names(r):
            if not _BOND.search(name):
                for code in _codes(r):
                    seen[code][name] += 1
    ours = {name for counts in seen.values() for name in counts if _is_named(name, company)}
    starts = tuple({names.short(name)[:5] for name in ours})          # as in shared_payments, spelling variants stay together
    for code, counts in seen.items():
        if sum(n for name, n in counts.items() if name in ours) >= 2 and sum(n for name, n in counts.items() if names.short(name).startswith(starts)) >= OWN_CODE * counts.total():
            own.add(code)
    return own | ({company.red6} if company.red6 else set())


def relevant(dated, companies):
    """The (day, row) pairs that can matter to these companies. From any run of days, company_trades finds the same in these as in all of them.

    Kept: records with a company's name or one of its codes, records with the same payment as one of those (they show an index split), and every
    earlier or later version of a kept record.
    """
    link = {}

    def chain(i):
        while (up := link.get(i, i)) != i:
            link[i] = link.get(up, up)
            i = up
        return i

    for _, r in dated:
        if r[_PARENT]:
            link[chain(r[_ID])] = chain(r[_PARENT])

    known = {}

    def named(r):
        key = r["Underlying Asset Name"], r["UPI Underlier Name"]
        if key not in known:
            known[key] = any(_is_named(name, company) for name in _names(r) for company in companies)
        return known[key]

    codes = {c.red6 for c in companies if c.red6}.union(*(_codes(r) for _, r in dated if named(r)))
    kept = {chain(r[_ID]) for _, r in dated if named(r) or codes & _codes(r)}
    payments = {_payment_key(r) for _, r in dated if r["Other payment amount"] and chain(r[_ID]) in kept}
    kept |= {chain(r[_ID]) for _, r in dated if r["Other payment amount"] and _payment_key(r) in payments}
    return [(day, r) for day, r in dated if chain(r[_ID]) in kept]


def _belongs(report, company, codes):
    return any(codes & _codes(r) or any(_is_named(name, company) for name in _names(r)) for r in (report.first, report.latest))


def found_as(reports, company):
    """The names DTCC uses for this company in senior CDS trades, most frequent first."""
    return tuple(name for name, _ in Counter(name for r in reports if _is_senior(r.latest) for name in _names(r.latest) if _is_named(name, company)).most_common())


def _payment_key(r):
    return r["Notional amount-Leg 1"], r["Other payment amount"], r["Execution Timestamp"][:10]


def shared_payments(reports):
    """Payments reported for two or more companies on one day: an index trade split into its members."""
    companies = defaultdict(set)
    for report in reports:
        r = report.latest
        cash = _number(r["Other payment amount"])
        if not cash or cash % 1000 == 0 or not _is_senior(r):       # round amounts can repeat by chance
            continue
        name = next((n for n in _names(r) if not _BOND.search(n)), None)
        if name:                        # five letters, so spelling variants of one company stay together
            companies[_payment_key(r)].add(re.sub(r"\W", "", name)[:5])
    return {key for key, names in companies.items() if len(names) > 1}


# ---------- one trade ----------
def _number(text):
    try:
        return float(text.split(";")[0].replace(",", "").rstrip("+"))
    except ValueError:
        return None


def _is_senior(r):
    return r["UPI FISN"].endswith("CDS Corp SN Sr")


def _spread_at(clean, coupon, years, rate):
    """Quoted spread for a clean upfront; None when it is above what 40% recovery allows."""
    try:
        return (1 - QUOTING_RECOVERY) * cds.hazard_from_upfront(clean, coupon, years, QUOTING_RECOVERY, rate)
    except cds.RecoveryImpossible:
        return None


def _candidates(cash, coupon, years, traded, rate):
    """(clean upfront, spread) for seller-paid and buyer-paid, leaving out a sign that no spread could produce."""
    built_up = cds.accrued(coupon, traded)
    found = []
    for clean in (built_up - cash, built_up + cash):
        try:
            found.append((clean, _spread_at(clean, coupon, years, rate)))
        except cds.NoSuchSpread:
            pass
    return found


def _agrees(spread, cash, coupon, years, traded, rate):
    coupons = (coupon,) if coupon in STANDARD_COUPONS else STANDARD_COUPONS
    options = [s for c in coupons for _, s in _candidates(cash, c, years, traded, rate) if s is not None]
    return any(abs(s - spread) <= max(0.0015, 0.2 * spread) for s in options)


def _read_trade(report, shared, asof, rate):
    r = report.latest
    maturity = date.fromisoformat(r["Expiration Date"]) if r["Expiration Date"] else None
    notional, capped = _number(r["Notional amount-Leg 1"]), "+" in r["Notional amount-Leg 1"]
    payment, coupon, spread = _number(r["Other payment amount"]), _number(r["Fixed rate-Leg 1"]), _number(r["Spread-Leg 1"])
    trade = CdsTrade(id=report.first[_ID], executed=datetime.fromisoformat(r["Execution Timestamp"].replace("Z", "+00:00")),
                     maturity=maturity, coupon=coupon, notional=r["Notional amount-Leg 1"], venue=r["Platform identifier"],
                     cash=payment / notional if payment and notional and not capped else None)
    no = lambda reason: replace(trade, rejected=reason)
    if not _is_senior(r):
        return no("not a senior single-name CDS")
    if report.cancelled:
        return no("cancelled")
    if report.first["Event type"] != "TRAD":
        return no(f"not a new trade ({report.first['Event type'] or 'no event type'})")
    if r["Package indicator"] == "TRUE":
        return no("part of a package")
    if _payment_key(r) in shared:
        return no("same payment as another company (index split)")
    if maturity is None or maturity <= asof:
        return no("already matured" if maturity else "no maturity date")
    if r["Other payment type"] not in ("", "UFRO"):
        return no("payment is not an upfront")
    if trade.cash and trade.cash > 1:       # often a notional typed in millions
        return no("upfront larger than the notional")
    years = (maturity - trade.traded).days / 365
    if spread is not None:
        spread = spread / 1e4 if r["Spread notation-Leg 1"] == "4" else spread
        if not PLAUSIBLE_SPREAD[0] <= spread <= PLAUSIBLE_SPREAD[1]:
            return no("spread in unclear units")
        if trade.cash and not _agrees(spread, trade.cash, coupon, years, trade.traded, rate):
            return no("spread contradicts the upfront")
        return replace(trade, reported_spread=spread, spreads=(spread,), settled_by="spread was reported")
    if coupon not in STANDARD_COUPONS:
        return no("no spread and no standard coupon")
    if not payment:
        return no("no price reported")
    if trade.cash is None:
        return no("upfront on a capped notional")
    options = _candidates(trade.cash, coupon, years, trade.traded, rate)
    return replace(trade, clean=tuple(c for c, _ in options), spreads=tuple(s for _, s in options),
                   settled_by="only one sign is possible" if len(options) == 1 else None)


def company_trades(reports, company, asof, rate, shared=None):
    """Every trade in the company, usable or not, oldest first."""
    shared = shared_payments(reports) if shared is None else shared
    trades, seen, codes = [], set(), company_codes(reports, company)
    for report in sorted((r for r in reports if _belongs(r, company, codes)), key=lambda r: (r.latest["Execution Timestamp"], r.first[_ID])):
        trade = _read_trade(report, shared, asof, rate)
        if trade.rejected is None:
            r = report.latest
            key = r["Execution Timestamp"], r["Expiration Date"], r["Notional amount-Leg 1"], r["Other payment amount"], r["Spread-Leg 1"]
            if key in seen:
                trade = replace(trade, rejected="reported twice")
            seen.add(key)
        trades.append(trade)
    return trades


# ---------- who paid ----------
def _choose(trade, evidence):
    """Index of the sign that other trades support, or None. The better one must be close and clearly closer."""
    near = [e.spreads[0] for e in evidence if e.id != trade.id and e.spreads[0] is not None
            and abs((e.traded - trade.traded).days) <= EVIDENCE_DAYS and abs((e.maturity - trade.maturity).days) <= EVIDENCE_YEARS * 365.25]
    if not near:
        return None, 0, None
    level = median(near)
    gaps = [abs(math.log(s / level)) if s is not None else math.inf for s in trade.spreads]
    best = gaps.index(min(gaps))
    if gaps[best] <= CLOSE and gaps[best] <= gaps[1 - best] / 3:
        return best, len(near), level
    return None, len(near), level


def settle_signs(trades):
    """Settle unsigned upfronts using only other trades in the same company. Settled trades then count as evidence."""
    trades = list(trades)
    while True:
        evidence = [t for t in trades if t.settled]
        changed = False
        for i, trade in enumerate(trades):
            if trade.rejected is not None or trade.settled:
                continue
            best, count, level = _choose(trade, evidence)
            if best is not None:
                trades[i] = replace(trade, clean=(trade.clean[best],), spreads=(trade.spreads[best],),
                                    settled_by=f"{count} other trade{'s' if count > 1 else ''} around {level * 1e4:,.0f} bp")
                changed = True
        if not changed:
            return trades
