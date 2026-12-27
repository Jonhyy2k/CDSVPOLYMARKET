"""SEC pages in the published shape: companyfacts and submissions. Values are invented."""
import json


def fact(value, end, start=None, form="10-Q", filed="2026-10-28", accn="0000092380-26-000100"):
    return {**({"start": start} if start else {}), "end": end, "val": value, "accn": accn, "fy": int(end[:4]), "fp": "Q3", "form": form, "filed": filed}


def facts(**tags):
    return {"cik": 92380, "entityName": "SOUTHWEST AIRLINES CO", "facts": {"us-gaap": {tag: {"label": tag, "description": tag, "units": {"USD": rows}} for tag, rows in tags.items()}}}


def flow(year, to_date, to_date_before):
    """A cash flow line as filed: last full year, nine months this year, nine months last year."""
    return [fact(year, "2025-12-31", "2025-01-01", "10-K", "2026-02-05", "0000092380-26-000010"), fact(to_date, "2026-09-30", "2026-01-01"), fact(to_date_before, "2025-09-30", "2025-01-01")]


STANDARD = dict(
    CashAndCashEquivalentsAtCarryingValue=[fact(3_000_000_000, "2025-12-31", form="10-K", filed="2026-02-05"), fact(2_500_000_000, "2026-09-30")],
    ShortTermInvestments=[fact(1_100_000_000, "2026-09-30")],
    LongTermDebtAndCapitalLeaseObligationsCurrent=[fact(2_153_000_000, "2026-09-30")],
    LongTermDebtAndCapitalLeaseObligations=[fact(3_734_000_000, "2026-09-30")],
    NetCashProvidedByUsedInOperatingActivities=flow(1_800_000_000, 1_900_000_000, 1_500_000_000),
    PaymentsToAcquirePropertyPlantAndEquipment=flow(2_600_000_000, 1_894_000_000, 1_994_000_000))


def submissions(*filings):
    """filings: (form, filed, items)"""
    recent = {"accessionNumber": [f"0000092380-26-{n:06}" for n in range(len(filings))], "filingDate": [f[1] for f in filings], "reportDate": [f[1] for f in filings],
              "form": [f[0] for f in filings], "items": [f[2] for f in filings], "primaryDocument": [f"doc{n}.htm" for n in range(len(filings))]}
    return {"cik": "0000092380", "name": "SOUTHWEST AIRLINES CO", "filings": {"recent": recent, "files": []}}


FILINGS = submissions(("8-K", "2026-12-01", "2.04,9.01"), ("10-Q", "2026-10-28", ""), ("8-K", "2026-10-27", "1.01,2.03,9.01"), ("8-K", "2026-10-20", "2.02,9.01"), ("8-K", "2025-03-01", "1.03"))
INSTANCE = b"""<?xml version="1.0" encoding="utf-8"?>
<xbrl xmlns="http://www.xbrl.org/2003/instance" xmlns:crwv="http://coreweave.com/20260930" xmlns:us-gaap="http://fasb.org/us-gaap/2026" xmlns:xbrldi="http://xbrl.org/2006/xbrldi" xmlns:iso4217="http://www.xbrl.org/2003/iso4217">
<context id="c-1"><entity><identifier scheme="http://www.sec.gov/CIK">0000092380</identifier></entity><period><startDate>2026-01-01</startDate><endDate>2026-09-30</endDate></period></context>
<context id="c-5"><entity><identifier scheme="http://www.sec.gov/CIK">0000092380</identifier></entity><period><instant>2026-09-30</instant></period></context>
<context id="c-6"><entity><identifier scheme="http://www.sec.gov/CIK">0000092380</identifier></entity><period><instant>2025-12-31</instant></period></context>
<context id="c-9"><entity><identifier scheme="http://www.sec.gov/CIK">0000092380</identifier><segment><xbrldi:explicitMember dimension="us-gaap:DebtInstrumentAxis">crwv:NotesMember</xbrldi:explicitMember></segment></entity><period><instant>2026-09-30</instant></period></context>
<unit id="usd"><measure>iso4217:USD</measure></unit>
<crwv:RecourseDebtCurrent contextRef="c-9" decimals="-6" unitRef="usd">77000000</crwv:RecourseDebtCurrent>
<crwv:RecourseDebtCurrent contextRef="c-5" decimals="-6" unitRef="usd">9183000000</crwv:RecourseDebtCurrent>
<crwv:RecourseDebtCurrent contextRef="c-6" decimals="-6" unitRef="usd">1</crwv:RecourseDebtCurrent>
<crwv:NonRecourseDebtCurrent contextRef="c-5" decimals="-6" unitRef="usd">1389000000</crwv:NonRecourseDebtCurrent>
<crwv:RecourseDebtNonCurrent contextRef="c-5" decimals="-6" unitRef="usd">32417000000</crwv:RecourseDebtNonCurrent>
<crwv:NonRecourseDebtNonCurrent contextRef="c-5" decimals="-6" unitRef="usd">3884000000</crwv:NonRecourseDebtNonCurrent>
</xbrl>"""
OWN = {"debt_due": ("RecourseDebtCurrent", "NonRecourseDebtCurrent"), "debt_later": ("RecourseDebtNonCurrent", "NonRecourseDebtNonCurrent")}
as_bytes = lambda page: json.dumps(page).encode()
