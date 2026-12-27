"""Builds DTCC records with the real column names. Values are invented but follow the shapes seen in the December 2026 files."""
import csv
import io
import itertools
import zipfile

_ids = itertools.count(7_000_000_000_000_000_001)

BASE = {
    "Original Dissemination Identifier": "", "Action type": "NEWT", "Event type": "TRAD", "Event timestamp": "2026-12-16T16:50:00Z",
    "Cleared": "I", "Execution Timestamp": "2026-12-16T16:47:27Z", "Effective Date": "2026-12-17", "Expiration Date": "2031-12-20",
    "Platform identifier": "BILT", "Notional amount-Leg 1": "4,000,000", "Notional currency-Leg 1": "USD", "Fixed rate-Leg 1": "0.05",
    "Spread-Leg 1": "", "Spread notation-Leg 1": "", "Other payment amount": "116668.00000", "Other payment type": "UFRO",
    "Other payment currency": "USD", "Underlier ID-Leg 1": "025ADX", "Underlying Asset Name": "American Airlines Group Inc.",
    "UPI Underlier Name": "SR SECD NT 144A", "Package indicator": "FALSE", "UPI FISN": "NA/CDS Corp SN Sr"}
SHORT = {"action": "Action type", "event": "Event type", "at": "Event timestamp", "executed": "Execution Timestamp", "maturity": "Expiration Date",
         "notional": "Notional amount-Leg 1", "coupon": "Fixed rate-Leg 1", "spread": "Spread-Leg 1", "notation": "Spread notation-Leg 1",
         "upfront": "Other payment amount", "payment": "Other payment type", "underlier": "Underlier ID-Leg 1", "name": "Underlying Asset Name",
         "bond": "UPI Underlier Name", "package": "Package indicator", "product": "UPI FISN", "replaces": "Original Dissemination Identifier"}


def row(**changes):
    record = {"Dissemination Identifier": str(next(_ids)), **BASE}
    record.update({SHORT[key]: value for key, value in changes.items()})
    return record


def follow_up(original, action, **changes):
    """A later record about `original`. EROR records arrive without a name, as they do in the real files."""
    record = {**original, "Dissemination Identifier": str(next(_ids)), "Original Dissemination Identifier": original["Dissemination Identifier"],
              "Action type": action, "Event type": "", "Event timestamp": "2026-12-17T09:00:00Z"}
    if action == "EROR":
        record.update({"Underlying Asset Name": "", "Underlier ID-Leg 1": ""})
    record.update({SHORT[key]: value for key, value in changes.items()})
    return record


def as_zip(rows):
    text = io.StringIO()
    writer = csv.DictWriter(text, list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    body = io.BytesIO()
    with zipfile.ZipFile(body, "w") as z:
        z.writestr("SEC_CUMULATIVE_CREDITS_2026_12_16.csv", text.getvalue().encode("utf-8-sig"))
    return body.getvalue()
