"""The report as plain text for a terminal. Formats numbers; calculates none beyond counts and medians for display."""
import textwrap
from collections import Counter
from statistics import median

from ..compare.costs import break_even_spread
from ..llm.contract import EVENTS, LABELS
from ..sources.edgar import FILING_DAYS, WATCH

BUCKETS = ((1.5, "under 1.5 years"), (3.5, "1.5 to 3.5 years"), (6, "3.5 to 6 years"), (100, "over 6 years"))
KINDS = {"filing": "Bankruptcy filing", "broad default": "Broad default"}
FLAGS = {
    "TENOR_MISMATCH": "the trades used mature more than a year from the cut-off. Longer CDS tend to overstate near-term odds for healthy companies and understate them for distressed ones",
    "FEW_TRADES": "the level rests on one trade",
    "STALE": "fewer than two of the trades used are from the last {recent} days",
    "SIGN_UNSETTLED": "DTCC does not say who paid the upfront, and no other trade in this company settles it",
    "SECURED_BOND": "the bond is backed by assets, so its spread is probably too low for the company's unsecured debt, and these odds are too low with it",
    "NO_CDS_TRADES": "No usable CDS trade in the last {oldest} days",
}

pct = lambda x, digits=2: "impossible" if x is None else f"{x:.{digits}%}"
bp = lambda x: "over the 40% recovery ceiling" if x is None else f"{x * 1e4:,.0f} bp"
day = lambda d: f"{d.day} {d:%b %Y}"
stamp = lambda t: f"{t:%Y-%m-%d %H:%M} UTC"
usd = lambda x: "n/a" if x is None else f"${x:,.0f}"
millions = lambda x: "not found" if x is None else f"{'-' if x < 0 else ''}${abs(x) / 1e6:,.0f}m"


def _wrap(text, indent):
    return textwrap.wrap(text, 110, initial_indent=indent, subsequent_indent=indent + "  ", break_long_words=False, break_on_hyphens=False)


def _table(rows, indent="  "):
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    return [(indent + "  ".join(cell.ljust(w) for cell, w in zip(r, widths))).rstrip() for r in rows]


def _odds(r):
    book, est, limits = r.book, r.estimate, r.config.limits
    bid = "no bid" if book.best_bid is None else f"{book.best_bid:.1%} bid"
    ask = "no ask" if book.best_ask is None else f"{book.best_ask:.1%} ask"
    lines = ["ODDS OF YES", f"  Polymarket  {bid}, {ask} [1][2]"]
    flag = lambda name: f"{name}: {FLAGS[name].format(recent=limits.recent_days, oldest=limits.oldest_days)}"
    if not est.selection.trades:
        lines += [f"  CDS         {FLAGS['NO_CDS_TRADES'].format(oldest=limits.oldest_days)} [3]"]
        if r.used:
            lines += [f"  Using       {r.used.name.lower()}, {pct(r.used.odds[r.config.base])} at {r.config.base:.0%} recovery", f"  Grade {r.used.grade}"] + [l for f in r.used.flags for l in _wrap(flag(f), "    ")]
        return lines
    if est.either:
        (low, high), (a, b) = est.either, est.either_spreads
        lines += [f"  CDS         not settled [3]", f"  Either {bp(a)} ({pct(low[r.config.base])}) or {bp(b)} ({pct(high[r.config.base])}), depending on who paid"]
    elif est.odds[r.config.base] is None:
        lines += [f"  CDS         at least {pct(est.floor)}, the odds at zero recovery [3][4]", f"  Recovery can be at most {est.max_recovery:.0%} at the traded price"]
    else:
        lines += [f"  CDS         {pct(est.odds[r.config.base])} at {r.config.base:.0%} recovery, from {bp(est.spread)} [3][4]"]
    return lines + [f"  Grade {est.selection.grade}"] + [l for f in est.selection.flags for l in _wrap(flag(f), "    ")]


def no_evidence(r):
    return f"None available. A senior unsecured bond spread under {r.config.limits.oldest_days} days old would give odds and a verdict. Type it into manual_inputs.yaml, under {r.entry.company.key}."


def _methods(r):
    rows = [["Method", "Grade"] + [f"{level:.0%}" for level in r.config.recoveries] + ["Spread", "Dated", "Based on"]]
    for m in r.methods:
        cells = [pct(m.odds[level]) if m.odds else "not settled" for level in r.config.recoveries]
        rows.append([m.name, m.grade] + cells + ["-" if m.spread is None else bp(m.spread), day(m.dated), m.detail])
    return ["ALL METHODS: DEFAULT ODDS BY RECOVERY. The first one is used"] + (_table(rows) if r.methods else _wrap(no_evidence(r), "  "))


def verdict_rows(r):
    """(side, verdict, why), each side followed by the same with holding rewards. They cannot turn weak evidence into a verdict, so then there is no second line."""
    return [row for s in r.sides for row in ((f"Buy {s.name}", s.verdict), *([("  with rewards", s.with_rewards.verdict)] if s.with_rewards and s.verdict.label != "NO VERDICT" else []))]


def rewards_note(r):
    w = r.rewards
    if w.problem:
        return f"Holding rewards are not counted: {w.problem}."
    if not w.pays:
        return "This market pays no holding rewards."
    pays = f"Polymarket pays holding rewards here: {w.rate * 100:g}% a year on the value of a position. It can change or stop them at any time."
    if all(s.verdict.label == "NO VERDICT" for s in r.sides):
        return f"{pays} They say nothing about the odds, so there is still no verdict."
    return f"{pays} The lines with rewards count them up to the cut-off at today's middle price."


def _verdict(r):
    return ["VERDICT"] + _table([(name, v.label, v.reason) for name, v in verdict_rows(r)]) + _wrap(rewards_note(r), "  ")


def _edge(r):
    lines = [f"RETURN OVER A T-BILL AT THE BEST PRICE (T-bill {pct(r.tbill)} on {day(r.tbill_day)} [4], taker fee rate {r.market.fee_rate:g} [1])"]
    if r.used and r.used.odds:
        head = ["Recovery", "Default odds"] + [f"{s.name} x{ratio:g}" for s in r.sides for ratio in r.ratios]
        cell = lambda s, recovery, ratio: "-" if (recovery, ratio) not in s.excess else pct(s.excess[recovery, ratio])
        lines += _table([head] + [[f"{recovery:.0%}", pct(pd)] + [cell(s, recovery, ratio) for s in r.sides for ratio in r.ratios]
                                  for recovery, pd in r.used.odds.items()])
        lines += [f"  x{r.ratios[0]:g} to x{r.ratios[-1]:g}: odds of YES as a multiple of the odds of a CDS default ({r.entry.kind} contract)"]
    no, yes = r.sides
    if no.cost:
        spread = break_even_spread(no.cost, r.growth, r.years, r.config.base)
        extra = "" if spread is None else f", a CDS spread of {bp(spread)} at {r.config.base:.0%} recovery"
        lines += [f"  NO beats a T-bill while the true odds of YES are below {pct(no.limit)}{extra}" if no.limit > 0 else "  NO cannot beat a T-bill at this price"]
    if yes.cost:
        lines += [f"  YES beats a T-bill while the true odds of YES are above {pct(yes.limit)}"]
    return lines


def _depth(r):
    rows = [["Order"] + [h for s in r.sides for h in (f"{s.name} average cost", "filled")]]
    for size in r.config.sizes:
        fills = [s.fills[size] for s in r.sides]
        rows.append([usd(size)] + [c for f in fills for c in ("-" if f.average_cost is None else f"{f.average_cost:.4f}", f"{f.filled:.0%}")])
    rows.append(["Capacity"] + [c for s in r.sides for c in (usd(s.capacity), "")])
    if any(s.with_rewards for s in r.sides):
        rows.append(["Capacity with rewards"] + [c for s in r.sides for c in (usd(s.with_rewards.capacity), "")])
    back = lambda s: f"-${s.round_trip.loss:,.2f}" + (f" ({s.round_trip.unsold_shares:,.0f} shares unsold)" if s.round_trip.unsold_shares > 0.5 else "")
    rows.append([f"{usd(r.config.round_trip)} in and out"] + [c for s in r.sides for c in (back(s) if s.cost else "-", "")])
    return ["DEPTH, FEES INCLUDED [2]"] + _table(rows) + ["  Capacity: dollars that still beat a T-bill at the base CDS odds"]


def _trades(r):
    usable = [t for t in r.trades if t.rejected is None]
    lines = [f"CDS TRADES, LAST {r.config.limits.oldest_days} DAYS [3]"] + (_wrap("Reported under: " + "; ".join(r.dtcc_names[:4]), "  ") if r.dtcc_names else ["  None under its name"])
    if used := r.estimate.selection.trades:
        lines += ["  Used for the odds:"] + _table([("Traded", "Matures", "Spread", "Who paid", "Notional", "Venue")] + [
            (day(t.traded), day(t.maturity), " or ".join(bp(s) for s in t.spreads), t.settled_by or "not settled", t.notional, t.venue) for t in used], "    ")
    if usable:
        rows, low = [("Maturity", "Trades", "Settled", "Median spread")], 0
        for high, label in BUCKETS:
            group = [t for t in usable if low <= (t.maturity - r.asof).days / 365 < high]
            known = [t.spreads[0] for t in group if t.settled and t.spreads[0] is not None]
            if group:
                rows.append((label, str(len(group)), str(sum(t.settled for t in group)), bp(median(known)) if known else "-"))
            low = high
        lines += ["  All usable trades:"] + _table(rows, "    ")
    if rejected := Counter(t.rejected for t in r.trades if t.rejected):
        lines += [f"  Not used: {sum(rejected.values())}"] + [f"    {n:>4}  {reason}" for reason, n in rejected.most_common()]
    return lines


PAYS = {"counts": "Yes", "does not count": "No", "unclear": "Unclear"}
SIDES = (("for_yes", "Case for YES"), ("for_no", "Case for NO"), ("would_change", "What would change the view"))
BY_CLAUDE = "Words by Claude, numbers by code. Claude can still be wrong about what they mean"


def short(quote, most=170):
    return quote if len(quote) <= most else quote[:quote.rindex(" ", 0, most)] + "..."


def term_rows(r):
    """(events, "Yes" or "No", the words in the rules), with events that rest on the same words together."""
    grouped = {}
    for name in EVENTS:
        ruling = getattr(r.contract.value.events, name)
        if ruling.answer != "unclear":
            grouped.setdefault((PAYS[ruling.answer], " ".join(ruling.quote.split())), []).append(LABELS[name])
    return sorted(((", ".join(names), pays, quote) for (pays, quote), names in grouped.items()), key=lambda row: row[1] != "Yes")


def unclear(r):
    return [LABELS[name] for name in EVENTS if getattr(r.contract.value.events, name).answer == "unclear"]


def claude_sources(r):
    """(what Claude wrote, model, time)"""
    found = [("Contract terms", r.contract)] if r.contract else []
    found += [(f"Facts from the 8-K of {day(e.filing.filed)}", e.answer) for e in r.events] + ([("Case for and against", r.case.answer)] if r.case else [])
    return list(dict.fromkeys((what, a.model, a.time) for what, a in found))


def _contract_by_claude(r):
    lines = [l for flag, text in r.warnings for l in _wrap(f"{flag}: {text}", "  ")]
    for names, pays, quote in term_rows(r):
        lines += _wrap(f"{pays:<4}{names}", "  ") + _wrap(f"“{quote}”", "        ")
    if open_ones := unclear(r):
        lines += _wrap("Unclear from the rules: " + ", ".join(open_ones), "  ")
    for u in r.contract.value.doubts:
        lines += _wrap(f"Doubt: {u.point}", "  ") + _wrap(f"“{' '.join(u.quote.split())}”", "        ")
    return ["CONTRACT [1]. Does it pay YES on this alone? Read by Claude; code checked that each quote is in the rules"] + lines


def _case(r):
    if not r.case:
        return ["CASE FOR AND AGAINST", "  Not available. The reason is under Sources"]
    lines = [f"CASE FOR AND AGAINST. {BY_CLAUDE}"]
    for side, title in SIDES:
        lines += [f"  {title}"] + [l for text, facts in getattr(r.case, side) for l in _wrap(f"- {text}" + (f" [{'; '.join(facts)}]" if facts else ""), "    ")]
    return lines


def _contract(r):
    if r.contract:
        return _contract_by_claude(r)
    lines = [l for flag, text in r.warnings for l in _wrap(f"{flag}: {text}", "  ")] + [f'  {flag}: "{quote}"' for flag, quote in r.terms.flags]
    return ["CONTRACT [1]"] + (lines or ["  No flags"]) + ["  Terms were read by keyword only. Read the rules before relying on them."]


def company_rows(c):
    """(measure, value, period, filing) for the latest balance sheet date."""
    f = c.figures
    def row(label, value, *names, flow=False):
        used = next((f[n] for n in names if n in f), None)
        return label, millions(value), "" if value is None else ("12 months to " if flow else "") + day(used.end), "" if value is None else f"{used.form} filed {day(used.filed)}"
    flow = lambda name: f[name].value if name in f else None
    return [row("Cash and short-term investments" if "investments" in f else "Cash", c.cash, "cash"), row("Debt", c.debt, "debt_later"), row("  of which due within a year", c.debt_due, "debt_due"),
            *([row("  of which due later", flow("debt_later"), "debt_later")] if c.debt is None and "debt_later" in f else []),
            row("Operating cash flow", flow("cash_flow"), "cash_flow", flow=True), row("Capital spending", flow("capital_spending"), "capital_spending", flow=True),
            row("Free cash flow", c.free_cash_flow, "cash_flow", flow=True)]


def watched(filing):
    return ", ".join(f"{meaning} ({number})" for number, meaning in filing.items if number in WATCH)


def _events(r, filing):
    return [l for e in r.events if e.filing == filing for l in _wrap(f"{e.fact.event}: {e.fact.summary}", "      ") + _wrap(f"“{' '.join(e.fact.quote.split())}”", "        ")]


def _company(r):
    c, lines = r.company, ["COMPANY, AS FILED WITH THE SEC. Not used in the odds"]
    if c and c.figures:
        lines += _table(company_rows(c))
    if c and c.filings is not None:
        found = [f for f in c.filings if f.watch]
        lines += [f"  8-Ks in the last {FILING_DAYS} days: {len(c.filings)}, with a watched item: {len(found)}"] + [l for f in found for l in (f"    {day(f.filed)}  {watched(f)}", f"      {f.url}", *_events(r, f))]
    return lines if len(lines) > 1 else lines + ["  Not available. The reason is under Sources"]


def _sources(r):
    times = sorted(s.retrieved_at for s in r.dtcc_sources)
    span = "none" if not times else stamp(times[0]) if stamp(times[0]) == stamp(times[-1]) else f"{stamp(times[0])} to {stamp(times[-1])}"
    lines = ["SOURCES", f"  [1] {r.market.source.url}  {stamp(r.market.source.retrieved_at)}", f"  [2] {r.book.source.url}  {stamp(r.book.source.retrieved_at)}",
             f"  [3] https://pddata.dtcc.com public single-name CDS trades, {len(times)} daily files  {span}",
             f"  [4] {r.tbill_source.url}  {stamp(r.tbill_source.retrieved_at)}"]
    if r.rewards.source:
        lines += [f"  Holding reward rate: {r.rewards.source.url}  {stamp(r.rewards.source.retrieved_at)}"]
    for m in r.methods:
        if m.name == "Index for its rating":
            lines += [f"  {m.name}: {r.index_source.url}  {stamp(r.index_source.retrieved_at)}"]
        elif m.name != "CDS trades":
            lines += _wrap(f"{m.name}: {m.source}, typed into manual_inputs.yaml, dated {day(m.dated)}", "  ")
        if m.name == "Rating history":
            lines += _wrap(f"Default rates: {r.config.default_rates_source}", "  ")
    lines += [f"  {what}: {s.url}  {stamp(s.retrieved_at)}" for what, s in (r.company.sources if r.company else ())]
    lines += [f"  {what}: {model}, {stamp(time)}" for what, model, time in claude_sources(r)]
    lines += [f"  Missing. {m}" for m in r.missing]
    if r.dtcc_missing:
        lines += [f"  Missing DTCC days, not published when asked: {', '.join(day(d) for d in r.dtcc_missing)}"]
    return lines


def render(r):
    c = r.entry.company
    head = [r.market.question, f"{c.name} ({f'CIK {c.cik}' if c.cik else 'not in the SEC list'}). {KINDS[r.entry.kind]} by {day(r.entry.cutoff)}, {(r.entry.cutoff - r.asof).days} days away. "
            f"As of {stamp(r.market.source.retrieved_at)}."]
    notes = ["NOTES", "  CDS odds include a risk premium, so they tend to overstate real-world odds. Nothing here corrects for that.",
             "  A verdict describes the numbers. It is not advice to trade."]
    return "\n\n".join("\n".join(part) for part in (head, _odds(r), _verdict(r), _methods(r), _edge(r), _depth(r), _trades(r), _company(r), _contract(r), _case(r), notes, _sources(r))) + "\n"
