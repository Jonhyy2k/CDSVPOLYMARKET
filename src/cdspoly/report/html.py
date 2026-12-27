"""One page to read or print. Plain HTML: no scripts, nothing loaded from outside, and all fetched text is escaped."""
from html import escape as e

from ..sources.edgar import FILING_DAYS
from .text import BY_CLAUDE, FLAGS, KINDS, SIDES, bp, claude_sources, company_rows, day, no_evidence, pct, rewards_note, short, stamp, term_rows, unclear, usd, verdict_rows, watched

STYLE = """
@page { size: A4; margin: 9mm }
* { box-sizing: border-box }
body { font: 12px/1.35 Arial, Helvetica, sans-serif; color: #111; background: #fff; max-width: 860px; margin: 0 auto; padding: 0 0 12px }
header { background: #111; color: #ddd; padding: 9px 12px; -webkit-print-color-adjust: exact; print-color-adjust: exact }
header h1 { color: #ffb000; font-size: 17px; margin: 0 0 2px }
main { padding: 0 12px }
.lead { font-size: 16px; font-weight: bold; margin: 11px 0 9px; line-height: 1.3 }
h2 { font-size: 12px; margin: 12px 0 3px; border-bottom: 1px solid #111 }
.two { display: grid; grid-template-columns: 1fr 1fr; gap: 0 22px }
.odds { font-size: 25px; font-weight: bold }
.odds small { display: block; font-size: 11px; font-weight: normal; color: #555 }
table { border-collapse: collapse; width: 100% }
th { background: #ededed; text-align: left; font-size: 11px; -webkit-print-color-adjust: exact; print-color-adjust: exact }
th, td { padding: 2px 6px; border-bottom: 1px solid #ddd; vertical-align: top }
td.n, th.n { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap }
p, ul { margin: 3px 0 } ul { padding-left: 16px }
.small, .small td { font-size: 10.5px; color: #444 } .small td { overflow-wrap: anywhere; padding: 1px 6px }
.cols { columns: 2; column-gap: 22px } .cols li { break-inside: avoid }
svg text { font: 11px Arial, Helvetica, sans-serif; fill: #111 } svg .axis { fill: #666; font-size: 10px }
@media print { body { zoom: .8 } a { color: #111 } .back { break-before: page } }
@media (max-width: 620px) { .two { grid-template-columns: 1fr } .wide { overflow-x: auto } }
"""
INK, AMBER, BAND = "#111111", "#b87400", "#d9d9d9"
QUOTE, FACTS = 100, 5                       # most characters of an 8-K quote, and most 8-K facts, on the page; the workbook has everything


def _event(r):
    return f"{r.entry.company.name} {'filing for bankruptcy' if r.entry.kind == 'filing' else 'defaulting'} by {day(r.entry.cutoff)}"


def _headline(r):
    bid, ask, base = r.book.best_bid, r.book.best_ask, r.config.base
    if bid is None and ask is None:
        market = f"Nobody is quoting {_event(r)} on Polymarket."
    else:
        quote = f"at {bid:.1%} to {ask:.1%}" if bid is not None and ask is not None else f"at no less than {bid:.1%}" if ask is None else f"at no more than {ask:.1%}"
        market = f"Polymarket puts {_event(r)} {quote}."
    if r.used is None:
        credit = "There is no usable credit evidence."
    elif not r.used.settled:
        low, high = (table[base] for table in r.estimate.either)
        credit = f"Credit markets imply either {pct(low)} or {pct(high)}, depending on who paid."
    elif r.used.odds[base] is None:
        credit = f"Credit markets imply at least {pct(r.estimate.floor)}."
    else:
        credit = f"Credit markets imply {pct(r.used.odds[base])}."
    return f"{market} {credit}"


def _chart(r):
    """Three rows on one scale: Polymarket's bid to ask, credit across recovery levels, and the range where neither side beats a T-bill."""
    no, yes = r.sides
    credit, dots = [], []
    if r.used and r.used.settled:
        credit = [pd for pd in r.used.odds.values() if pd is not None]
        dots = [r.used.odds[r.config.base]] if r.used.odds[r.config.base] is not None else [r.estimate.floor]
    elif r.used:
        dots = [table[r.config.base] for table in r.estimate.either if table[r.config.base] is not None]
    quotes = [q for q in (r.book.best_bid, r.book.best_ask) if q is not None]
    limits = [min(1, max(0, s.limit)) for s in (no, yes) if s.limit is not None]
    top = max([*credit, *dots, *quotes, *limits, 0.02]) * 1.08
    step = next(s for s in (0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.25) if top / s <= 8)
    x = lambda v: 150 + 440 * min(v, top) / top
    out = [f'<svg viewBox="0 0 836 104" width="100%" role="img" aria-label="{e(_headline(r))}">']
    for n in range(int(top / step) + 1):
        out.append(f'<line x1="{x(n * step):.1f}" y1="6" x2="{x(n * step):.1f}" y2="84" stroke="#eeeeee"/><text class="axis" x="{x(n * step):.1f}" y="98" text-anchor="middle">{n * step:.{0 if step >= 0.01 else 1}%}</text>')
    levels = [f"{level:.0%}" for level, pd in (r.used.odds.items() if r.used else ()) if pd is not None]
    span = lambda values, y, colour, height, tip: f'<rect x="{x(min(values)):.1f}" y="{y - height / 2}" width="{max(3, x(max(values)) - x(min(values))):.1f}" height="{height}" fill="{colour}"><title>{e(tip)}</title></rect>'
    rows = [("Polymarket", 18, " to ".join(f"{q:.1%}" for q in quotes) + (" bid to ask" if len(quotes) == 2 else " one side only") if quotes else "no orders"),
            ("Credit", 45, (f"{pct(min(credit))} to {pct(max(credit))} at {levels[0]} to {levels[-1]} recovery" if len(set(credit)) > 1 else pct(credit[0])) if credit
             else " or ".join(pct(d) for d in dots) if dots else "no evidence"),
            ("Neither beats a T-bill", 72, f"{pct(min(limits))} to {pct(max(limits))} true odds" if len(limits) == 2 else "not known")]
    if quotes:
        out.append(span(quotes, 18, INK, 12, "Polymarket: " + rows[0][2]))
    if credit:
        out.append(span(credit, 45, AMBER, 6, "Credit: " + rows[1][2]))
    out += [f'<circle cx="{x(d):.1f}" cy="45" r="5.5" fill="{AMBER}" stroke="#fff" stroke-width="2"><title>{pct(d)}</title></circle>' for d in dots]
    if len(limits) == 2:
        out.append(span(limits, 72, BAND, 12, "True odds at which neither NO nor YES beats a T-bill: " + rows[2][2]))
    for name, y, label in rows:
        out.append(f'<text x="0" y="{y + 4}">{name}</text><text x="604" y="{y + 4}">{e(label)}</text>')
    return "".join(out) + "</svg>"


def _table(head, rows, numeric=(), small=False):
    cell = lambda tag, n, v: f'<{tag}{" class=n" if n in numeric else ""}>{v}</{tag}>'
    body = "".join("<tr>" + "".join(cell("td", n, e(str(v))) for n, v in enumerate(row)) + "</tr>" for row in rows)
    return f'<table{" class=small" if small else ""}>' + ("<tr>" + "".join(cell("th", n, e(h)) for n, h in enumerate(head)) + "</tr>" if head else "") + body + "</table>"


def _grade(r):
    if not r.used:
        return "<p>No grade.</p>"
    limits = r.config.limits
    flags = "".join(f"<li>{e(f)}: {e(FLAGS[f].format(recent=limits.recent_days, oldest=limits.oldest_days))}</li>" for f in r.used.flags)
    return f"<p><b>Grade {r.used.grade}</b>, from {e(r.used.name)}: {e(r.used.detail)}, latest {day(r.used.dated)}.</p>" + (f"<ul>{flags}</ul>" if flags else "")


def _depth(r):
    average = lambda f: "-" if f.average_cost is None else f"{f.average_cost:.4f}" + ("" if f.filled > 0.9999 else f" ({f.filled:.0%} filled)")
    rows = [[usd(size)] + [average(s.fills[size]) for s in r.sides] for size in r.config.sizes]
    rows.append(["Dollars that beat a T-bill"] + [usd(s.capacity) if s.cost else "-" for s in r.sides])
    if any(s.with_rewards for s in r.sides):
        rows.append(["The same with rewards"] + [usd(s.with_rewards.capacity) if s.cost else "-" for s in r.sides])
    rows.append([f"Lost on {usd(r.config.round_trip)} in and straight out"] + [f"${s.round_trip.loss:,.2f}" if s.cost else "-" for s in r.sides])
    return _table(["Order", "NO, average cost", "YES, average cost"], rows, numeric=(1, 2))


def _methods(r):
    rows = [[m.name, m.grade] + [pct(m.odds[level]) if m.odds else "not settled" for level in r.config.recoveries] + [bp(m.spread) if m.spread else "-", day(m.dated)] for m in r.methods]
    return _table(["Method", "Grade"] + [f"{level:.0%} rec." for level in r.config.recoveries] + ["Spread", "Dated"], rows, numeric=range(2, 3 + len(r.config.recoveries))) if rows else f"<p>{e(no_evidence(r))}</p>"


def _company(r):
    c = r.company
    if c and c.figures:
        rows = company_rows(c)
        filings = sorted({f for *_, f in rows if f})
        figures = _table(["As filed", "US$", "Period"], [(label, value, period.replace("12 months", "12m")) for label, value, period, _ in rows], numeric=(1, 2)) + f'<p class="small">From the {e(", ".join(filings))}.</p>'
    else:
        figures = "<p>Not available. The reason is under What is missing.</p>"
    if not c or c.filings is None:
        return figures, "<p>Not available. The reason is under What is missing.</p>"
    found = [f for f in c.filings if f.watch]
    facts = [x for f in found[:4] for x in r.events if x.filing == f]
    said = lambda f: "".join(f'<br>{e(x.fact.summary)} <span class="small">“{e(short(x.fact.quote, QUOTE))}”</span>' for x in facts[:FACTS] if x.filing == f)
    rows = "".join(f'<li>{day(f.filed)}: <a href="{e(f.url)}">{e(watched(f))}</a>{said(f)}</li>' for f in found[:4])
    more = f"<p>{len(found) - 4} more in the workbook.</p>" if len(found) > 4 else ""
    if len(facts) > FACTS:
        more += f"<p>{len(facts) - FACTS} more fact{'s' if len(facts) > FACTS + 1 else ''} in the workbook.</p>"
    return figures, f"<p>{len(c.filings)} in the last {FILING_DAYS} days, {len(found)} with a watched item.</p><ul>{rows}</ul>{more}"


def _list(lines):
    return "<ul>" + "".join(f"<li>{line}</li>" for line in lines) + "</ul>"


def _contract(r):
    warnings = [f"<b>{e(flag)}</b>: {e(text)}" for flag, text in r.warnings]
    if not r.contract:
        lines = warnings + [f"<b>{e(flag)}</b>: “{e(quote)}”" for flag, quote in r.terms.flags]
        return "<h2>Contract terms, read by keyword only</h2>" + (_list(lines) if lines else "<p>No flags.</p>")
    open_ones, doubts = unclear(r), [f"Doubt: {e(u.point)}" for u in r.contract.value.doubts]
    rows = [(names, pays, f"“{short(quote)}”") for names, pays, quote in term_rows(r)]
    return ("<h2>Does it pay YES on this alone? Read by Claude, quotes checked by code</h2>" + _table(["Event", "Pays", "The words in the rules"], rows, small=True)
            + _list(warnings + ([f"Unclear from the rules: {e(', '.join(open_ones))}"] if open_ones else []) + doubts))


def _case(r):
    if not r.case:
        return ""
    points = lambda side: _list(e(text) + (f' <span class="small">[{e("; ".join(facts))}]</span>' if facts else "") for text, facts in getattr(r.case, side))
    first, second, third = (f"<h2>{title}</h2>{points(side)}" for side, title in SIDES)
    return f'<div class="two"><section>{first}</section><section>{second}</section></div>{third}<p class="small">{BY_CLAUDE}.</p>'


def _source(what, where, when):
    """The address is behind the name, so a printed page shows only the site."""
    site = where.removeprefix("https://").split("/")[0]
    return f'<a href="{e(where)}">{e(what)}</a>, {e(site)}, {e(when)}' if where.startswith("https://") else f"{e(what)}, {e(where)}, {e(when)}"


def _sources(r):
    times = sorted(s.retrieved_at for s in r.dtcc_sources)
    rows = [("Market and rules", r.market.source.url, stamp(r.market.source.retrieved_at)), ("Order book", r.book.source.url.split("?")[0], stamp(r.book.source.retrieved_at)),
            (f"CDS trades, {len(times)} daily files", "https://pddata.dtcc.com", stamp(times[-1]) if times else "-"), (f"T-bill, {r.tbill:.2%} on {day(r.tbill_day)}", r.tbill_source.url, stamp(r.tbill_source.retrieved_at))]
    if r.rewards.source:
        rows.append(("Holding reward rate", r.rewards.source.url, stamp(r.rewards.source.retrieved_at)))
    for m in r.methods:
        if m.name == "Index for its rating":
            rows.append((m.name, r.index_source.url, stamp(r.index_source.retrieved_at)))
        elif m.name != "CDS trades":
            rows.append((m.name, m.source, f"typed in, dated {day(m.dated)}"))
    rows += [(what, s.url, stamp(s.retrieved_at)) for what, s in (r.company.sources if r.company else ())]
    by_model = {}
    for what, model, time in claude_sources(r):
        by_model.setdefault(model, []).append((what, time))
    for model, parts in by_model.items():
        first, last = (stamp(pick(time for _, time in parts)) for pick in (min, max))
        rows.append(("; ".join(what for what, _ in parts), f"by Claude, {model}", first if first == last else f"{first} to {last}"))
    return f'<ul class="small cols">{"".join(f"<li>{_source(*row)}</li>" for row in rows)}</ul>'


def build(r, path):
    missing = r.missing + [f"DTCC file for {day(d)}: not published when asked" for d in r.dtcc_missing]
    verdicts = _table(["", "Verdict", "Why"], [(name, v.label, v.reason) for name, v in verdict_rows(r)]) + f'<p class="small">{e(rewards_note(r))}</p>'
    figures, filings = _company(r)
    body = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>{e(r.entry.company.name)}: Polymarket against credit</title><style>{STYLE}</style></head><body>
<header><h1>POLYMARKET AGAINST CREDIT</h1>{e(r.market.question)}<br>{KINDS[r.entry.kind]} by {day(r.entry.cutoff)}, {(r.entry.cutoff - r.asof).days} days away. As of {stamp(r.market.source.retrieved_at)}</header>
<main><p class="lead">{e(_headline(r))}</p>
<div class="wide">{_chart(r)}</div>
<h2>Verdict</h2>{verdicts}
<div class="two"><section><h2>How good is the credit evidence?</h2>{_grade(r)}</section>
<section><h2>Depth, fees included</h2>{_depth(r)}</section></div>
<h2>Default odds by method</h2><div class="wide">{_methods(r)}</div>
<div class="two"><section><h2>Company, not used in the odds</h2>{figures}</section>
<section><h2>Recent 8-Ks</h2>{filings}</section></div>
{_case(r)}
<div{' class="back"' if r.contract else ""}>{_contract(r)}
<h2>What is missing</h2>{_list(e(m) for m in missing) if missing else "<p>Nothing.</p>"}
<h2>Sources</h2>{_sources(r)}
<p class="small">CDS odds include a risk premium, so they tend to overstate real-world odds. Nothing here corrects for that. A verdict describes the numbers. It is not advice to trade.</p></div>
</main></body></html>
"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8", newline="\n")
