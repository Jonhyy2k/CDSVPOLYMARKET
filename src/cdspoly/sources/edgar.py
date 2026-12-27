"""Company figures and 8-Ks from SEC EDGAR. A figure counts only if it belongs to the company's latest balance sheet date."""
import json
import re
from dataclasses import dataclass
from datetime import date, timedelta
from urllib.parse import quote
from xml.etree import ElementTree

from ..http import SourceUnavailable
from ..store import NotSaved

FACTS = "https://data.sec.gov/api/xbrl/companyfacts/CIK{:010d}.json"
SUBMISSIONS = "https://data.sec.gov/submissions/CIK{:010d}.json"
FOLDER = "https://www.sec.gov/Archives/edgar/data/{}/{}/"
FILING_DAYS = 180

# Accepted tags, best first
BALANCES = {
    "cash": ("CashAndCashEquivalentsAtCarryingValue", "Cash"),
    "investments": ("ShortTermInvestments", "MarketableSecuritiesCurrent", "AvailableForSaleSecuritiesDebtSecuritiesCurrent", "DebtSecuritiesCurrent"),
    "short_debt": ("ShortTermBorrowings", "ShortTermBankLoansAndNotesPayable", "CommercialPaper", "OtherShortTermBorrowings"),
}
DEBT = (        # (due within a year, later). The two must come from one row: some tags include finance leases and others do not
    ("DebtCurrent", "LongTermDebtAndCapitalLeaseObligations"),
    ("DebtCurrent", "LongTermDebtNoncurrent"),
    ("LongTermDebtAndCapitalLeaseObligationsCurrent", "LongTermDebtAndCapitalLeaseObligations"),
    ("LongTermDebtCurrent", "LongTermDebtNoncurrent"),
    ("NotesPayableCurrent", "LongTermNotesAndLoans"),
    ("NotesPayableCurrent", "LongTermNotesPayable"),
)
WHOLE = {"DebtCurrent", "NotesPayableCurrent"}      # already hold short-term borrowings
FLOWS = {                                           # each choice is one tag, or several to add up
    "cash_flow": (("NetCashProvidedByUsedInOperatingActivities",), ("NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",)),
    "capital_spending": (("PaymentsToAcquirePropertyPlantAndEquipment",), ("PaymentsToAcquireProductiveAssets",), ("PaymentsForFlightEquipment", "PaymentsToAcquireOtherProductiveAssets")),
}
ITEMS = {
    "1.01": "Agreement signed", "1.02": "Agreement ended", "1.03": "Bankruptcy", "1.05": "Cybersecurity incident", "2.01": "Assets bought or sold", "2.02": "Results",
    "2.03": "New debt", "2.04": "Debt payment accelerated", "2.05": "Restructuring costs", "2.06": "Write-downs", "3.01": "Delisting notice", "3.02": "Unregistered share sale",
    "3.03": "Change to holders' rights", "4.01": "Auditor changed", "4.02": "Past accounts not reliable", "5.01": "Change of control", "5.02": "Directors or officers",
    "5.03": "Bylaws", "5.07": "Shareholder vote", "7.01": "Investor disclosure", "8.01": "Other events", "9.01": "Exhibits"}
WATCH = {"1.01", "1.02", "1.03", "2.04", "3.01"}


@dataclass(frozen=True)
class Figure:
    value: float
    start: date | None              # None for a balance
    end: date
    tag: str
    form: str
    filed: date
    accession: str
    parts: tuple = ()               # the Figures behind it. Several tags: one each. One tag over 12 months: last full year, this year to date, same period last year


@dataclass(frozen=True)
class Filing:
    form: str
    filed: date
    accession: str
    url: str
    items: tuple = ()               # (number, meaning)

    @property
    def watch(self):
        return any(number in WATCH for number, _ in self.items)


@dataclass(frozen=True)
class Accounts:
    figures: dict
    filings: list | None            # None when the list could not be had
    sources: list                   # (what, Source)

    def _sum(self, needed, extra=None):
        if needed not in self.figures:
            return None
        return self.figures[needed].value + (self.figures[extra].value if extra in self.figures else 0)

    @property
    def cash(self):
        return self._sum("cash", "investments")

    @property
    def debt_due(self):
        return self._sum("debt_due", "short_debt")

    @property
    def debt(self):
        return None if self.debt_due is None or "debt_later" not in self.figures else self.debt_due + self.figures["debt_later"].value

    @property
    def free_cash_flow(self):
        return self.figures["cash_flow"].value - self.figures["capital_spending"].value if {"cash_flow", "capital_spending"} <= set(self.figures) else None


def _year(start, end):
    return 350 <= (end - start).days <= 380


def _twelve_months(rows, end):
    """The year to `end`: reported whole, or last full year + this year to date - same period last year."""
    spans = {(f.start, f.end): f for f in rows}
    ending = [f for f in rows if f.end == end]
    if whole := next((f for f in ending if _year(f.start, end)), None):
        return whole
    latest = min((f for f in ending if (end - f.start).days < 350), key=lambda f: f.start, default=None)
    if latest is None:
        return None
    year = next((f for (start, stop), f in spans.items() if stop == latest.start - timedelta(1) and _year(start, stop)), None)
    before = year and next((f for (start, stop), f in spans.items() if start == year.start and abs((end - stop).days - 365) <= 8), None)
    if not before:
        return None
    return Figure(year.value + latest.value - before.value, before.end + timedelta(1), end, latest.tag, latest.form, latest.filed, latest.accession, (year, latest, before))


def _add(parts):
    """One Figure for several tags of the same filing and period."""
    if len(parts) == 1:
        return parts[0]
    return Figure(sum(p.value for p in parts), parts[0].start, parts[0].end, " + ".join(p.tag for p in parts), parts[0].form, parts[0].filed, parts[0].accession, tuple(parts))


def read_facts(body, asof):
    """measure -> Figure, from what had been filed by `asof`. Measures without a figure at the latest balance sheet date are left out."""
    from edgar.entity.parser import EntityFactsParser           # takes two seconds to import
    parsed = EntityFactsParser.parse_company_facts(json.loads(body))
    if parsed is None:
        raise ValueError("edgartools could not read the SEC's company facts")
    wanted = {tag for tags in [*BALANCES.values(), *DEBT, *(t for choices in FLOWS.values() for t in choices)] for tag in tags}
    latest = {}                                                  # (tag, start, end) -> the most recently filed value
    for f in parsed.get_all_facts():
        tag = f.concept.split(":")[-1]
        if tag in wanted and f.taxonomy == "us-gaap" and f.unit == "USD" and f.numeric_value is not None and f.filing_date <= asof and f.form_type.startswith(("10-K", "10-Q")):
            key = (tag, f.period_start, f.period_end)
            if key not in latest or f.filing_date >= latest[key].filed:
                latest[key] = Figure(f.numeric_value, f.period_start, f.period_end, tag, f.form_type, f.filing_date, f.accession)
    end = max((f.end for f in latest.values() if f.start is None), default=None)
    balance = lambda tag: latest.get((tag, None, end))
    found = {name: next((f for tag in tags if (f := balance(tag))), None) for name, tags in BALANCES.items()}
    due, later = next(((balance(a), balance(b)) for a, b in DEBT if balance(a) and balance(b)), (None, None))
    if not due:                                                 # only one half on the balance sheet: that half is shown, and no total
        halves = [next((f for pair in DEBT if (f := balance(pair[n]))), None) for n in (0, 1)]
        due, later = halves if None in halves else (None, None)
    found |= {"debt_due": due, "debt_later": later}
    if due and due.tag in WHOLE:
        found["short_debt"] = None
    year = lambda tag: _twelve_months([f for f in latest.values() if f.tag == tag and f.start], end)
    for name, choices in FLOWS.items():
        found[name] = next((_add(parts) for tags in choices if all(parts := [year(tag) for tag in tags])), None)
    return {name: f for name, f in found.items() if f}


def read_filings(body, cik, asof, days=FILING_DAYS):
    """8-Ks of the last `days` days, newest first."""
    recent = json.loads(body)["filings"]["recent"]
    rows = zip(recent["form"], recent["filingDate"], recent["accessionNumber"], recent["primaryDocument"], recent["items"])
    found = []
    for form, filed, accession, document, items in rows:
        filed = date.fromisoformat(filed)
        if form in ("8-K", "8-K/A") and asof - timedelta(days) <= filed <= asof:
            numbers = [n.strip() for n in items.split(",") if n.strip()]
            found.append(Filing(form, filed, accession, _folder(cik, accession) + quote(document), tuple((n, ITEMS.get(n, "Other")) for n in numbers)))
    return sorted(found, key=lambda f: f.filed, reverse=True)


def _folder(cik, accession):
    return FOLDER.format(int(cik), re.sub(r"\D", "", accession))


def instance_of(body, cik, end):
    """The data file of the 10-Q or 10-K whose balance sheet is dated `end`."""
    recent = json.loads(body)["filings"]["recent"]
    for form, filed, reported, accession, document in zip(*(recent[k] for k in ("form", "filingDate", "reportDate", "accessionNumber", "primaryDocument"))):
        if form in ("10-Q", "10-K") and reported == end.isoformat() and document.endswith(".htm"):
            return Filing(form, date.fromisoformat(filed), accession, _folder(cik, accession) + quote(document.removesuffix(".htm") + "_htm.xml"))
    return None


def read_own(body, tags, end, form, filed, accession):
    """Balances under the tags named in registry.yaml. The SEC's company facts leave out tags a company made up itself. tags: measure -> tags to add up."""
    if b"<!DOCTYPE" in body or b"<!ENTITY" in body:
        raise ValueError("the filing's data file declares XML entities")
    root, x = ElementTree.fromstring(body), "{http://www.xbrl.org/2003/instance}"
    whole = {c.get("id") for c in root.iter(f"{x}context") if c.findtext(f"{x}period/{x}instant") == end.isoformat() and c.find(f".//{x}segment") is None and c.find(f".//{x}scenario") is None}
    dollars = {u.get("id") for u in root.iter(f"{x}unit") if [m.text for m in u.iter(f"{x}measure")] == ["iso4217:USD"]}
    values = {el.tag.split("}")[-1]: float(el.text) for el in root if el.get("contextRef") in whole and el.get("unitRef") in dollars and el.text}
    return {name: _add([Figure(values[t], None, end, t, form, filed, accession) for t in names]) for name, names in tags.items() if all(t in values for t in names)}


LABELS = {"cash": "Cash", "investments": "Short-term investments", "debt_due": "Debt due within a year", "debt_later": "Debt due later", "cash_flow": "Operating cash flow", "capital_spending": "Capital spending"}


def load(raw, company, asof):
    """(Accounts or None, sentences on what is missing). Never stops a report: these figures do not enter the odds."""
    if company.cik is None:
        return None, [f"Company figures: {company.name} is not in the SEC's list, so there are no filings to read"]
    sources, missing = [], []

    def get(what, name, url, starts=b"{"):
        try:
            body, source = raw.get("sec", name, url, starts=starts, keep_failure=True)
        except (SourceUnavailable, NotSaved) as problem:
            missing.append(f"{what}: {problem}")
            return None
        sources.append((what, source))
        return body

    facts = get("Company figures", f"facts_{company.cik}.json", FACTS.format(company.cik))
    listed = get("Recent 8-Ks", f"submissions_{company.cik}.json", SUBMISSIONS.format(company.cik))
    figures = read_facts(facts, asof) if facts else {}
    end = max((f.end for f in figures.values()), default=None)
    if company.debt_tags and listed and end:                     # named by hand, so they come before the standard ones
        if filing := instance_of(listed, company.cik, end):
            if body := get("Debt, from the filing", f"instance_{filing.accession}.xml", filing.url, starts=b"<?xml"):
                figures = {k: v for k, v in figures.items() if k != "short_debt"} | read_own(body, company.debt_tags, end, filing.form, filing.filed, filing.accession)
    if facts and not end:
        missing.append("Company figures: no balance sheet in the SEC's company facts")
    if end:
        until = f"{end.day} {end:%b %Y}"
        missing += [f"{label}: its filings do not give a full 12 months to {until} under an accepted tag" if name in FLOWS else f"{label}: no accepted tag has a figure at {until}"
                    + (", so only cash is counted" if name == "investments" else "") for name, label in LABELS.items() if name not in figures]
    filings = read_filings(listed, company.cik, asof) if listed else None
    return Accounts(figures, filings, sources), missing
