"""Phase 0, throwaway: is there enough public CDS data to compare with Polymarket?

Usage: python phase0/gate0.py [YYYY-MM-DD]     (as-of date, default today)

Saves raw responses under data/raw/{date}/ first, then reads only those files, so a
second run on the same date is offline. Standard library only. No LLM, no login.
"""
import csv, gzip, io, json, math, pathlib, re, statistics, sys, urllib.error, urllib.parse, urllib.request, zipfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

sys.stdout.reconfigure(encoding="utf-8")
ASOF = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else date.today()
ROOT = pathlib.Path(__file__).resolve().parent.parent
RAW, OUT = ROOT / "data/raw" / ASOF.isoformat(), ROOT / "data/phase0"
DAYS = 90
RATE, RECOVERY = 0.04, 0.40     # ASSUMPTIONS: only used to test whether a payment's sign is ambiguous

# Hand-checked: Polymarket name -> (pattern for DTCC names, RED6 code seen beside that name in DTCC data).
# Anything not listed is searched by name automatically and any hit is printed for review.
KNOWN = {
    "NVIDIA": (r"\bNVIDIA\b", "6D76CM"), "CoreWeave": (r"\bCOREWEAVE\b", "239FAV"),
    "American Airlines": (r"\bAMERICAN AIRLINES\b", "025ADX"), "Southwest Airlines": (r"\bSOUTHWEST AIR(LINE)?L?S\b", "8C8BB5"),
    "United Airlines": (r"\bUNITED AIRLINES\b", "999C5H"), "Delta Air Lines": (r"\bDELTA AIR ?LINES\b|\bDELTAAR\b", "26BA97"),
    "Carvana": (r"\bCARVANA\b", "15AEEF"), "Xerox": (r"\bXEROX\b", "9HC533"), "JetBlue": (r"\bJET ?BLUE\b", None),
    "MicroStrategy": (r"\bMICROSTRATEGY\b|^STRATEGY INC", None), "Alaska Airlines": (r"\bALASKA AIR", None),
    "Frontier Airlines": (r"\bFRONTIER (AIR|GROUP)", None), "Allegiant": (r"\bALLEGIANT\b", None),
    "Payward": (r"\bPAYWARD\b|\bKRAKEN\b", None), "C3.ai": (r"\bC3[. ]?AI\b", None), "OpenAI": (r"\bOPEN ?AI\b", None),
    "SpaceX": (r"\bSPACEX\b|\bSPACE EXPLORATION", None), "JC Penney": (r"\bPENNEY\b", None), "D. E. Shaw": (r"\bD\.? ?E\.? SHAW\b", None),
    "Rivian": (r"\bRIVIAN\b", None), "Lucid": (r"\bLUCID\b", None), "IREN": (r"\bIREN\b|\bIRIS ENERGY\b", None),
    "easyJet": (r"\bEASYJET\b", None), "Wizz Air": (r"\bWIZZ\b", None), "Jet2": (r"\bJET2\b", None),
}


def fetch(url):
    # Gamma answers 406 to pages above 50 items unless gzip is accepted
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "*/*", "Accept-Encoding": "gzip"})
    body = urllib.request.urlopen(req, timeout=60).read()
    return gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body


def parallel(fn, items):
    with ThreadPoolExecutor(6) as ex:
        return list(ex.map(fn, items))


# ---------- download ----------
def get_dtcc(d):
    name = f"SEC_CUMULATIVE_CREDITS_{d:%Y_%m_%d}.zip"
    path = RAW / "dtcc" / name
    if not path.exists():
        try:
            body = fetch("https://pddata.dtcc.com/ppd/api/report/cumulative/sec/" + name)
        except urllib.error.HTTPError as e:
            return d, f"HTTP {e.code}"
        if body[:2] != b"PK":
            return d, "not a zip"
        path.write_bytes(body)
    return d, "ok"


def load_events():
    """Every open event, by cursor (offset paging is refused past 2,100)."""
    events, cursor, page, note = {}, None, 0, "complete"
    while True:
        path = RAW / "polymarket" / f"events_{page:04d}.json.gz"
        if not path.exists():
            q = {"closed": "false", "limit": 100} | ({"after_cursor": cursor} if cursor else {})
            try:
                path.write_bytes(gzip.compress(fetch("https://gamma-api.polymarket.com/events/keyset?" + urllib.parse.urlencode(q))))
            except urllib.error.HTTPError as e:
                note = f"INCOMPLETE, HTTP {e.code} on page {page}"
                break
        d = json.loads(gzip.decompress(path.read_bytes()))
        events.update({e["id"]: e for e in d["events"]})
        cursor, page = d.get("next_cursor"), page + 1
        if not cursor:
            break
    qs = ["bankruptcy", "bankrupt", "chapter 11", "insolvency", "default", "debt default", "credit default", "go bankrupt", "receivership"]
    for i, q in enumerate(qs):      # second route, as a cross-check
        path = RAW / "polymarket" / f"search_{i}.json.gz"
        if not path.exists():
            path.write_bytes(gzip.compress(fetch("https://gamma-api.polymarket.com/public-search?" + urllib.parse.urlencode(
                {"q": q, "limit_per_type": 50, "events_status": "active"}))))
        for e in json.loads(gzip.decompress(path.read_bytes())).get("events") or []:
            events.setdefault(e["id"], e)
    return list(events.values()), note


# ---------- Polymarket ----------
CREDIT = re.compile(r"credit event|creditor|liquidation|bankrupt|chapter (7|11)\b|insolven|receivership|\bdefaults?\b|miss(es|ed)? .{0,20}payment", re.I)
COMPANY = re.compile(r"^Will (.+?) (?:announce|file|declare|go|enter|default|be declared)\b", re.I)


def credit_markets(events):
    found = []
    for e in events:
        for m in e.get("markets") or []:
            if not m.get("closed") and CREDIT.search(m.get("question") or ""):
                hit = COMPANY.search(m["question"])
                price = json.loads(m.get("outcomePrices") or "[null]")[0]
                found.append(dict(company=hit.group(1).strip() if hit else None, question=m["question"], slug=m["slug"], event=e["slug"],
                                  end=(m.get("endDate") or "")[:10], yes=float(price) if price else None, version=m.get("version")))
    return found


# ---------- DTCC ----------
def num(s):
    try:
        return float(s.split(";")[0].replace(",", "").replace("+", ""))
    except ValueError:
        return None


def load_dtcc():
    rows = []
    for f in sorted((RAW / "dtcc").glob("*.zip")):
        with zipfile.ZipFile(f) as z:
            for n in z.namelist():
                for r in csv.DictReader(io.StringIO(z.read(n).decode("utf-8-sig"))):
                    r["_name"] = f'{r["Underlying Asset Name"]} | {r["UPI Underlier Name"]}'.upper().replace(";", " ")
                    rows.append(r)
    return rows


def final_state(rows):
    """Follow each NEWT through its corrections. Returns [(original, final version, cancelled?)]."""
    by_id = {r["Dissemination Identifier"]: r for r in rows}

    def root(r):
        seen = set()
        while (o := r["Original Dissemination Identifier"]) and o in by_id and o not in seen:
            seen.add(o)
            r = by_id[o]
        return r["Dissemination Identifier"]

    chains = defaultdict(list)
    for r in rows:
        chains[root(r)].append(r)
    out = []
    for rid, chain in chains.items():
        if by_id[rid]["Action type"] != "NEWT":
            continue                # the trade itself is outside the window; this is only a later event on it
        chain.sort(key=lambda r: (r["Event timestamp"], int(r["Dissemination Identifier"])))
        final, cancelled = by_id[rid], False
        for r in chain:
            if r["Action type"] == "EROR":
                cancelled = True
            elif r["Action type"] in ("CORR", "REVI"):
                final, cancelled = r, False
        out.append((by_id[rid], final, cancelled))
    return out


def accrued(coupon, traded):
    """Premium accrued since the last 20 Mar/Jun/Sep/Dec, as a fraction of notional (Act/360)."""
    start = max(d for y in (traded.year - 1, traded.year) for mth in (3, 6, 9, 12) if (d := date(y, mth, 20)) <= traded)
    return coupon * ((traded - start).days + 1) / 360


def clean_upfront(s, c, t):
    k = RATE + s / (1 - RECOVERY)
    return (s - c) * (1 - math.exp(-k * t)) / k


def solve(target, c, t):
    """Spread whose clean upfront equals target. None if no spread does; inf if above the 40% recovery ceiling."""
    if target < clean_upfront(1e-6, c, t):
        return None
    if target > clean_upfront(50, c, t):
        return math.inf
    lo, hi = 1e-6, 50.0
    for _ in range(80):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if clean_upfront(mid, c, t) < target else (lo, mid)
    return lo


def both_signs(paid, c, t, traded):
    a = accrued(c, traded)
    return solve(paid + a, c, t), solve(a - paid, c, t)     # buyer pays, seller pays


def judge(orig, r, cancelled, basket_keys):
    """Returns (reason rejected or 'usable', details)."""
    traded = datetime.fromisoformat(r["Execution Timestamp"].replace("Z", "+00:00")).date()
    d = dict(traded=traded, maturity=r["Expiration Date"], coupon=r["Fixed rate-Leg 1"], notional=r["Notional amount-Leg 1"],
             upfront=r["Other payment amount"], spread_field=r["Spread-Leg 1"], venue=r["Platform identifier"], id=r["Dissemination Identifier"])
    fisn, event = r["UPI FISN"], orig["Event type"]
    if not re.search(r"CDS Corp SN Sr$", fisn):
        return "not a senior single-name CDS", d
    if cancelled:
        return "cancelled", d
    if event != "TRAD":
        return "novation, compression or corporate action", d
    if r["Package indicator"] == "TRUE":
        return "package", d
    if (r["Notional amount-Leg 1"], r["Other payment amount"], traded) in basket_keys:
        return "same payment on 2+ companies (hidden basket)", d
    if not r["Expiration Date"] or date.fromisoformat(r["Expiration Date"]) <= ASOF:
        return "CDS already matured", d
    t = (date.fromisoformat(r["Expiration Date"]) - traded).days / 365
    n, up, c, s = num(r["Notional amount-Leg 1"]), num(r["Other payment amount"]), num(r["Fixed rate-Leg 1"]), num(r["Spread-Leg 1"])
    capped, kind = "+" in r["Notional amount-Leg 1"], r["Other payment type"]
    if kind not in ("", "UFRO"):
        return "payment is not a plain upfront", d
    if s is not None:
        s = s / 1e4 if r["Spread notation-Leg 1"] == "4" else s
        if not 0.0005 <= s <= 0.5:
            return "spread field in unclear units", d
        if up and n and not capped:
            fits = [x for cc in ((c,) if c in (0.01, 0.05) else (0.01, 0.05)) for x in both_signs(up / n, cc, t, traded) if x is not None]
            if not any(abs(x - s) <= max(0.0015, 0.2 * s) for x in fits):
                return "spread field contradicts the upfront", d
        return "usable", d | dict(method="spread reported", ambiguous=False, low=s, high=s)
    if c not in (0.01, 0.05):
        return "no spread and no standard coupon", d
    if not up:
        return "no price reported", d
    if capped or not n:
        return "upfront on a capped notional", d
    pays, gets = both_signs(up / n, c, t, traded)
    return "usable", d | dict(method="from upfront", ambiguous=gets is not None, low=gets if gets is not None else pays, high=pays)


def main():
    for sub in ("dtcc", "polymarket"):
        (RAW / sub).mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    status = parallel(get_dtcc, [ASOF - timedelta(days=i) for i in range(DAYS + 1)])
    events, note = load_events()
    rows = load_dtcc()
    print(f"As of {ASOF}. DTCC files: {sum(s == 'ok' for _, s in status)} of {len(status)}; missing: {[(d.isoformat(), s) for d, s in status if s != 'ok']}")
    print(f"DTCC records: {len(rows):,}. Open Polymarket events read: {len(events):,} ({note})\n")

    markets = credit_markets(events)
    by_company = defaultdict(list)
    print("NOT MATCHED TO A COMPANY (check these by eye)")
    for m in markets:
        if m["company"]:
            by_company[re.sub(r"\s+(Airways|Inc\.?)$", "", m["company"])].append(m)
        else:
            print("  ", m["question"], "|", m["event"])

    trades = final_state(rows)
    issuers = defaultdict(set)
    generic = re.compile(r"^(NT|SR|SUB|JR|GTD|BD|BOND|NOTE|MEDIUM|SHORT|GLOBAL|FXD|FLTG|NO NAME|DEB|MTN|SECD|1ST|USD|EUR|GBP|[A-Z]{2}\w{9}\d$)|CDS USD| CDS ")
    for o, r, x in trades:
        if r["Other payment amount"] and r["UPI FISN"].endswith("CDS Corp SN Sr"):
            name = next((p.strip() for p in r["_name"].split(" | ") if p.strip() and not generic.search(p.strip())), None)
            if name:                # first 5 letters, so spelling variants of one issuer are not counted as two issuers
                issuers[(r["Notional amount-Leg 1"], r["Other payment amount"], date.fromisoformat(r["Execution Timestamp"][:10]))].add(re.sub(r"\W", "", name)[:5])
    # round payments can repeat by chance, so only odd amounts count as evidence of a basket
    baskets = {k for k, v in issuers.items() if len(v) >= 2 and (num(k[1]) or 0) % 1000}

    print("\nDTCC NAMES MATCHED TO EACH COMPANY"); table, log = [], []
    for co, ms in sorted(by_company.items(), key=lambda kv: kv[0].lower()):
        pat, red = KNOWN.get(co, (r"\b" + re.escape(co.upper()) + r"\b", None))
        mine = [(o, r, x) for o, r, x in trades if re.search(pat, r["_name"]) or re.search(pat, o["_name"]) or (red and red in o["Underlier ID-Leg 1"])]
        names = Counter(r["_name"].split(" | ")[0].strip() or r["_name"].split(" | ")[1].strip() for _, r, _ in mine)
        print(f"  {co}{'' if co in KNOWN else ' (auto)'}: {dict(names.most_common(6)) or 'none'}")
        reasons, good, seen = Counter(), [], set()
        for o, r, x in sorted(mine, key=lambda z: z[1]["Execution Timestamp"]):
            why, d = judge(o, r, x, baskets)
            key = (r["Execution Timestamp"], d["maturity"], d["notional"], d["upfront"], d["spread_field"])
            if why == "usable" and key in seen:
                why = "duplicate report"
            seen.add(key)
            log.append(dict(company=co, result=why) | d)
            if why == "usable":
                good.append(d)
            else:
                reasons[why] += 1
        table.append((co, ms, good, reasons, len(mine)))

    in30 = lambda g: [d for d in g if (ASOF - d["traded"]).days <= 30]
    print("\nUSABLE TRADES PER COMPANY (maturity counts use years left from today, 90-day window)")
    print(f"{'company':20}{'last cutoff':>12}{'YES':>7} |{'30d':>5}{'90d':>5} |{'<1.5y':>6}{'1.5-3':>6}{'3-4.5':>6}{'4.5-5.5':>8}{'>5.5':>5} |{'ambig 30d':>10}{'ambig 90d':>10} |{'raw':>5}{'grade-A 30d':>12}")
    for co, ms, good, _, raw in sorted(table, key=lambda x: (-len(in30(x[2])), -len(x[2]), x[0].lower())):
        last = max(ms, key=lambda m: m["end"])
        yrs = [(date.fromisoformat(d["maturity"]) - ASOF).days / 365 for d in good]
        b = [sum(lo <= y < hi for y in yrs) for lo, hi in ((0, 1.5), (1.5, 3), (3, 4.5), (4.5, 5.5), (5.5, 99))]
        amb = lambda g: f"{sum(d['ambiguous'] for d in g) / len(g):.0%}" if g else "-"
        near = max((sum(abs((date.fromisoformat(d["maturity"]) - date.fromisoformat(m["end"])).days) <= 366 for d in in30(good)) for m in ms), default=0)
        print(f"{co[:19]:20}{last['end']:>12}{last['yes'] if last['yes'] is not None else '?':>7} |{len(in30(good)):>5}{len(good):>5} |{b[0]:>6}{b[1]:>6}{b[2]:>6}{b[3]:>8}{b[4]:>5} |{amb(in30(good)):>10}{amb(good):>10} |{raw:>5}{near:>12}")

    print("\nWHAT THE TWO POSSIBLE SIGNS MEAN (last 30 days, 4.5-5.5y, median basis points; needs the 4% rate and 40% recovery assumptions)")
    bp = lambda v: "above 40% recovery ceiling" if math.isinf(v) else f"{v * 1e4:,.0f}"
    for co, _, good, _, _ in table:
        g = [d for d in in30(good) if 4.5 <= (date.fromisoformat(d["maturity"]) - ASOF).days / 365 < 5.5]
        if g:
            rep = [d["low"] for d in g if d["method"] == "spread reported"]
            up = [d for d in g if d["method"] == "from upfront"]
            print(f"  {co:20} reported spread: {bp(statistics.median(rep)) if rep else '-'} (n={len(rep)});  from upfront: "
                  + (f"{bp(statistics.median(d['low'] for d in up))} or {bp(statistics.median(d['high'] for d in up))} (n={len(up)})" if up else "-"))

    print("\nEVIDENCE THAT COULD SETTLE THE SIGN (trades over 2 years long whose spread is certain, 90 days, basis points)")
    for co, _, good, _, _ in table:
        g = [d["low"] for d in good if not d["ambiguous"] and (date.fromisoformat(d["maturity"]) - d["traded"]).days > 730]
        if good:
            print(f"  {co:20} n={len(g):<4}" + (f" median {bp(statistics.median(g))}, range {bp(min(g))} to {bp(max(g))}" if g else " none"))

    print("\nWHY TRADES WERE REJECTED (90 days)")
    for co, _, _, reasons, raw in table:
        if raw:
            print(f"  {co}: {dict(reasons.most_common())}")

    print("\nOPEN MARKETS FOR COMPANIES WITH ANY USABLE TRADE")
    for co, ms, good, _, _ in table:
        for m in sorted(ms, key=lambda m: m["end"]) if good else []:
            print(f"  {co:20}{m['end']}  YES {m['yes']}  {m['version']}  {m['slug']}")

    passed = [t for t in table if in30(t[2])]
    live = [t[0] for t in passed if max(m["end"] for m in t[1]) > (ASOF + timedelta(days=30)).isoformat()]
    clear = [t[0] for t in passed if any(not d["ambiguous"] for d in in30(t[2]))]
    print(f"\nGATE 0: {len(passed)} companies with a usable trade in the last 30 days (needed: 5): {[t[0] for t in passed]}")
    print(f"  of these, with a contract running more than 30 more days: {len(live)}: {live}")
    print(f"  of these, with at least one trade whose sign is not ambiguous: {len(clear)}: {clear}")
    with open(OUT / f"trades_{ASOF}.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, ["company", "result", "traded", "maturity", "coupon", "notional", "upfront", "spread_field", "venue", "id", "method", "ambiguous", "low", "high"])
        w.writeheader()
        w.writerows(log)
    print(f"\nEvery trade, used or rejected: data/phase0/trades_{ASOF}.csv")


if __name__ == "__main__":
    main()
