"""The rebuilt gaps, and the test on them, as workbooks. Values, not formulas."""
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

_moment = lambda text: text and datetime.fromisoformat(text).replace(tzinfo=None)       # Excel has no time zones; the headers say UTC
PERCENT, DAY, MOMENT, POINTS = "0.00%", "dd/mm/yyyy", "dd/mm/yyyy hh:mm", "+0.0;-0.0;0.0"

DAILY = [       # header, width, number format, value
    ("US day", 12, DAY, lambda r: _moment(r["asof"])), ("Market", 58, None, lambda r: r["market_slug"]), ("Company", 13, None, lambda r: r["company"]),
    ("Polymarket middle price", 12, PERCENT, lambda r: r["mid"]), ("Price time (UTC)", 17, MOMENT, lambda r: _moment(r["mid_time"])),
    ("Last trade", 10, PERCENT, lambda r: r["last_trade"]), ("Last trade time (UTC)", 17, MOMENT, lambda r: _moment(r["last_trade_time"])),
    ("Trades in 24 hours", 10, "0", lambda r: r["trades_24h"]), ("CDS odds", 10, PERCENT, lambda r: r["odds"]),
    ("Gap, points", 10, POINTS, lambda r: None if None in (r["odds"], r["mid"]) else (r["odds"] - r["mid"]) * 100), ("CDS spread, bp", 10, "#,##0", lambda r: r["spread"] and r["spread"] * 1e4),
    ("Grade", 8, None, lambda r: r["grade"]), ("Newest CDS trade", 12, DAY, lambda r: _moment(r["dated"])), ("Days since first price", 10, "0", lambda r: r["market_day"]),
    ("Flags", 30, None, lambda r: r["flags"] or None), ("Missing", 60, None, lambda r: r["missing"])]
SUMMARY = [
    ("Market", 58, None, lambda l: l["market"]), ("First day", 12, DAY, lambda l: _moment(l["first"])), ("Days", 8, "0", lambda l: l["days"]),
    ("Days with both", 10, "0", lambda l: l["both"]), ("Of those, with a trade", 12, "0", lambda l: l["traded"]),
    ("Middle gap, points", 12, POINTS, lambda l: None if l["gap"] is None else l["gap"] * 100),
    ("Middle gap on days with a trade", 16, POINTS, lambda l: None if l["gap_traded"] is None else l["gap_traded"] * 100)]
NOTES = ["Gap: CDS odds minus Polymarket's price, in percentage points.",
         "Polymarket's history holds only the middle of bid and ask. Without trades that can be far from anyone's opinion, so look at the days with a trade.",
         "Price: the latest in the 24 hours to 21:00 UTC. CDS odds: 40% recovery unless config.yaml says otherwise, from trades published by the day before.",
         "Sources: data-api.polymarket.com, pddata.dtcc.com and FRED (DGS1). Written by cdspoly rebuild; values, not formulas."]


def _sheet(sheet, columns, rows):
    for n, (header, width, form, value) in enumerate(columns, 1):
        cell = sheet.cell(1, n, header)
        cell.font, cell.fill = Font(name="Arial", size=10, bold=True), PatternFill("solid", fgColor="ECECEC")
        cell.alignment = Alignment(wrap_text=True, vertical="top")
        sheet.column_dimensions[get_column_letter(n)].width = width
        for line, r in enumerate(rows, 2):
            cell = sheet.cell(line, n, value(r))
            cell.font = Font(name="Arial", size=10)
            if form:
                cell.number_format = form
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{len(rows) + 1}"


def build(rows, lines, path):
    book = Workbook()
    summary, daily = book.active, book.create_sheet("Daily")
    summary.title = "Summary"
    _sheet(summary, SUMMARY, lines)
    for n, note in enumerate(NOTES, len(lines) + 3):
        summary.cell(n, 1, note).font = Font(name="Arial", size=10, italic=True)
    _sheet(daily, DAILY, rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    book.save(path)


TESTS = [       # rows are (days ahead, name, Fit)
    ("Days ahead", 8, "0", lambda r: r[0]), ("Test", 36, None, lambda r: r[1]), ("Slope", 9, "0.00", lambda r: r[2].slope), ("Standard error", 10, "0.00", lambda r: r[2].error),
    ("95% range, low", 10, "0.00", lambda r: r[2].low), ("95% range, high", 10, "0.00", lambda r: r[2].high), ("Days", 8, "0", lambda r: r[2].days),
    ("Companies", 11, "0", lambda r: r[2].companies), ("Separate periods", 10, "0", lambda r: r[2].periods), ("Error grouped by", 11, None, lambda r: r[2].grouped_by)]
MOVES = [       # rows are (days ahead, Move)
    ("Days ahead", 8, "0", lambda r: r[0]), ("US day", 12, DAY, lambda r: r[1].asof), ("Market", 58, None, lambda r: r[1].market), ("Company", 13, None, lambda r: r[1].company),
    ("Polymarket that day", 12, PERCENT, lambda r: r[1].price), ("CDS odds that day", 10, PERCENT, lambda r: r[1].odds), ("Gap, points", 10, POINTS, lambda r: r[1].gap * 100),
    ("Polymarket later", 12, PERCENT, lambda r: r[1].later), ("Move, points", 10, POINTS, lambda r: r[1].change * 100),
    ("Trade on the later day", 11, None, lambda r: "yes" if r[1].traded_later else "no")]
TEST_NOTES = ["Slope: points Polymarket moved towards CDS for each point of gap (CDS odds minus Polymarket).",
              "The sheet Days holds every day of the main test. To check a slope, use SLOPE on the columns Move and Gap over the rows of one number of days ahead; SLOPE ignores filters.",
              "The rules, fixed before any result was seen, are in section 8 of PROJECT_BRIEF.md. Exploratory. Written by cdspoly predict."]


def build_test(results, path):
    book = Workbook()
    summary, days = book.active, book.create_sheet("Days")
    summary.title = "Result"
    lines = [(r.ahead, name, f) for r in results for name, f in [*r.tests.items(), *((f"Only {c}", f) for c, f in r.alone.items())]]
    _sheet(summary, TESTS, lines)
    for n, note in enumerate([f"{r.ahead} days ahead: {r.answer}" for r in results] + TEST_NOTES, len(lines) + 3):
        summary.cell(n, 1, note).font = Font(name="Arial", size=10, italic=True)
    _sheet(days, MOVES, [(r.ahead, m) for r in results for m in r.main])
    path.parent.mkdir(parents=True, exist_ok=True)
    book.save(path)
