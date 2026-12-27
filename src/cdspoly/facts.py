"""The facts of a report as short texts, for the case for and against. Code makes every comparison here, so Claude does not have to."""
from .llm.contract import EVENTS, LABELS
from .llm.narrative import Fact
from .report.text import KINDS, bp, company_rows, day, millions, pct


FLAGS = {           # flag: (in words without numbers, which Claude would copy, and which way it points)
    "TENOR_MISMATCH": ("The trades used mature long after the cut-off. That tends to overstate near-term odds for healthy companies and understate them for distressed ones", None),
    "FEW_TRADES": ("The level rests on a single trade", None),
    "STALE": ("Most of the trades used are not recent", None),
    "SIGN_UNSETTLED": ("The trade files do not say who paid the upfront", None),
    "SECURED_BOND": ("The bond is backed by assets, so its spread is probably too low for unsecured debt: the true odds are probably higher than these", "yes"),
}
WORSE = {"bankruptcy", "missed payment or default", "debt demanded early", "debt exchange", "delisting notice"}


def _against_credit(r, odds):
    bid, ask = r.book.best_bid, r.book.best_ask
    if bid is not None and bid > odds:
        return "Polymarket's bid is above the odds that credit implies: Polymarket is more worried than credit", "no"
    if ask is not None and ask < odds:
        return "Polymarket's ask is below the odds that credit implies: Polymarket is less worried than credit", "yes"
    return "The odds that credit implies are not outside Polymarket's bid and ask, so they do not disagree", None


def _credit(r):
    m, base = r.used, r.config.base
    if m is None:
        return [Fact("credit_evidence", "Credit evidence", "None: no recent usable CDS trade, no bond and no rating")]
    found = [Fact("credit_grade", "Quality of the credit evidence", f"Grade {m.grade} on a scale from A, the best, to D. From: {m.name}")]
    found += [Fact(f"credit_flag_{n}", "Weakness of the credit evidence", FLAGS[f][0], points_to=FLAGS[f][1]) for n, f in enumerate(m.flags, 1)]
    if not m.settled:
        return found + [Fact("credit_unsettled", "Credit odds", "Not settled: the trades fit very different odds, depending on who paid")]
    odds = [pd for pd in m.odds.values() if pd is not None]
    if m.odds[base] is not None:
        words, side = _against_credit(r, m.odds[base])
        found += [Fact("credit_odds", "Odds of default implied by credit, base case", pct(m.odds[base]), True), Fact("price_against_credit", "Polymarket against credit", words, points_to=side)]
    elif m.name == "CDS trades" and r.estimate.floor is not None:
        words, side = _against_credit(r, r.estimate.floor)
        found += [Fact("credit_floor", "Lowest odds of default that credit allows", pct(r.estimate.floor), True),
                  Fact("credit_floor_reason", "Why only the lowest odds are known", "The traded price rules out the usual recovery, so credit gives a lowest value for the odds and no single figure"),
                  *([Fact("price_against_credit", "Polymarket against credit", words.replace("the odds that credit implies", "the lowest odds that credit allows"), points_to="yes")] if side == "yes" else [])]
    if len(set(odds)) > 1:
        found += [Fact("credit_odds_low", "Lowest odds from credit over the recovery levels", pct(min(odds)), True), Fact("credit_odds_high", "Highest odds from credit over the recovery levels", pct(max(odds)), True)]
    if m.spread is not None:
        found.append(Fact("credit_spread", "Credit spread behind those odds", bp(m.spread), True))
    if m.name == "CDS trades":
        found.append(Fact("risk_premium", "What CDS odds hold", "CDS odds include a risk premium, so they tend to overstate real-world odds", points_to="no"))
    return found


def _company(c):
    if not c or not c.figures:
        return []
    period = {label.strip(): when for label, _, when, _ in company_rows(c)}
    figure = lambda id, label, value, when: [Fact(id, f"{label}, {when}", millions(value), True)] if value is not None else []
    found = figure("cash", "Cash and short-term investments", c.cash, period.get("Cash and short-term investments") or period.get("Cash"))
    found += figure("debt", "Total debt", c.debt, period["Debt"]) + figure("debt_due", "Debt due within a year", c.debt_due, period["of which due within a year"])
    found += figure("free_cash_flow", "Free cash flow", c.free_cash_flow, period["Free cash flow"])
    if c.cash is not None and c.debt_due is not None:
        found.append(Fact("cash_against_debt_due", "Cash against debt due", f"Cash {'covers' if c.cash >= c.debt_due else 'does not cover'} the debt due within a year", points_to="no" if c.cash >= c.debt_due else "yes"))
    if c.cash is not None and c.debt is not None:
        found.append(Fact("cash_against_debt", "Cash against total debt", f"Total debt is {'larger' if c.debt > c.cash else 'not larger'} than cash"))
    if c.free_cash_flow is not None:
        found.append(Fact("cash_flow_sign", "Direction of free cash flow", f"Free cash flow was {'negative: the company spent more than it took in' if c.free_cash_flow < 0 else 'positive'} over the last year", points_to="yes" if c.free_cash_flow < 0 else "no"))
    return found


def _contract(r):
    note = ("A bankruptcy filing is rarer than a CDS default, because some defaults never reach a court" if r.entry.kind == "filing"
            else "This contract also pays on some events that do not trigger CDS, so it can pay without a CDS default")
    found = [Fact("contract_kind", "Kind of contract", f"{KINDS[r.entry.kind]}. {note}", points_to="no" if r.entry.kind == "filing" else "yes"), Fact("days_left", "Days left until the cut-off", str((r.entry.cutoff - r.asof).days), True), Fact("cutoff", "Cut-off", day(r.entry.cutoff), True)]
    if r.contract:
        by = lambda answer: ", ".join(LABELS[n] for n in EVENTS if getattr(r.contract.value.events, n).answer == answer)
        found += [Fact(id, label, text) for id, label, text in (("pays_on", "Enough for a Yes", by("counts")), ("does_not_pay_on", "Not enough for a Yes", by("does not count")), ("unclear_events", "Unclear from the rules whether enough", by("unclear"))) if text]
        found += [Fact(f"doubt_{n}", "Doubt about the rules", u.point) for n, u in enumerate(r.contract.value.doubts, 1)]
    if any(flag == "LATER_EVENTS_CAN_COUNT" for flag, _ in r.warnings):
        found.append(Fact("later_events", "Events after the cut-off", "Some events shortly after the cut-off can still count, and the odds from credit stop at the cut-off", points_to="yes"))
    return found


def facts_of(r):
    quotes = [Fact(id, label, f"{q:.1%}", True) for id, label, q in (("market_bid", "Polymarket bid for Yes", r.book.best_bid), ("market_ask", "Polymarket ask for Yes", r.book.best_ask)) if q is not None]
    found = [Fact("market", "The question", r.market.question)] + (quotes or [Fact("no_quotes", "Polymarket", "Nobody is quoting this market")]) + _credit(r) + _contract(r) + _company(r.company)
    found += [Fact(f"filing_{n}", f"8-K filed {day(e.filing.filed)}", f"{e.fact.event}: {e.fact.summary}", points_to="yes" if e.fact.event in WORSE else "no" if e.fact.event == "debt repaid" else None) for n, e in enumerate(r.events, 1)]
    return found + [Fact(f"missing_{n}", "Missing", text) for n, text in enumerate((m for m in r.missing if "Claude" not in m), 1)]
