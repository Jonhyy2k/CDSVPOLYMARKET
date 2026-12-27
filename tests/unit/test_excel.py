"""The workbook's structure. tests/excel checks its formulas in Excel itself."""
import re

import openpyxl
import pytest
from dtcc_rows import row
from sec_pages import STANDARD, as_bytes, facts, flow
from test_polymarket import listing
from test_report import NOW, ONE_PERCENT, PAYS, SLUG, SOUTHWEST, Web, quoted
from test_terms import FILING

from cdspoly.http import SourceUnavailable

SHEETS = ["Summary", "Inputs", "Contract", "CDS", "Credit", "Company", "Case", "Edge", "Depth", "Sensitivity", "History", "Sources"]
BLUE, GREEN, BLACK = "000000FF", "00008000", "00000000"


@pytest.fixture
def workbook(report, home):
    def build(*arguments, **options):
        code, out, err = report(*arguments, **options)
        assert code == 0, err
        path = home / "reports" / "2026-12-26" / f"{SLUG}.xlsx"
        assert str(path) in out
        return openpyxl.load_workbook(path)
    return build


def texts(sheet):
    return [str(c.value) for r in sheet.iter_rows() for c in r if c.value is not None]


def test_sheets_are_the_ones_in_the_brief_in_order(workbook):
    assert workbook().sheetnames == SHEETS


def test_every_trade_is_listed_with_its_reason(workbook):
    book = workbook(web=Web(trades=ONE_PERCENT + [quoted(0.01, package="TRUE"), quoted(0.02, "2026-10-01T15:00:00Z")]))
    listed = texts(book["CDS"])
    assert listed.count("used") == 2
    assert "part of a package" in listed
    assert "usable, not used" in listed


def test_input_formula_and_link_colours(workbook):
    for sheet in workbook():
        for cell in (c for r in sheet.iter_rows() for c in r if c.value is not None and c.row > 2):
            if cell.data_type == "f" and cell.font.sz > 8:              # 8 point is working, always grey
                assert cell.font.color.rgb == (GREEN if "!" in cell.value else BLACK), (sheet.title, cell.coordinate, cell.value)
            if sheet.title == "Inputs" and cell.data_type == "n":
                assert cell.font.color.rgb == BLUE, cell.coordinate


@pytest.mark.parametrize("sheet", ["Summary", "Edge"])
def test_result_sheets_hold_no_typed_numbers(workbook, sheet):
    assert [c.coordinate for r in workbook()[sheet].iter_rows() for c in r if c.data_type == "n" and c.value is not None] == []


def test_text_from_outside_never_becomes_a_formula(workbook):
    hostile = '=HYPERLINK("http://evil.example","click")'
    market = listing(question=hostile + " bankruptcy by December 31, 2027?", description=hostile + "\n" + FILING + "\n+1+1\n@SUM(A1)")
    book = workbook(web=Web(market=market, trades=[quoted(0.01, underlier="8C8BB5"), quoted(0.01, "2026-12-17T15:00:00Z") | {"Platform identifier": "=1+1"}]))
    formulas = [c.value for s in book for r in s.iter_rows() for c in r if c.data_type == "f"]
    assert not [f for f in formulas if "HYPERLINK" in f or f in ("=1+1",)]
    assert any(t.startswith("=HYPERLINK") for t in texts(book["Contract"]))


def test_control_characters_in_the_rules_do_not_stop_the_report(workbook):
    assert workbook(web=Web(market=listing(description=FILING + "\x00\x0b\x1b[2J")))


def test_formulas_only_point_at_cells_that_hold_something(workbook):
    book = workbook(web=Web(trades=[row(**{**SOUTHWEST, "coupon": "0.05", "upfront": "116668.00000", "payment": "UFRO"})]))
    for sheet in book:
        for cell in (c for r in sheet.iter_rows() for c in r if c.data_type == "f"):
            for name, column, line in re.findall(r"(?:(\w+)!)?\$?([A-Z]{1,2})\$?(\d+)", re.sub(r'"[^"]*"', "", cell.value)):
                target = book[name] if name else sheet
                assert target[f"{column}{line}"].value is not None, (sheet.title, cell.coordinate, cell.value[:120])


def test_a_locked_workbook_is_explained(report, home, monkeypatch):
    def locked(self, path):
        raise PermissionError(13, "in use", str(path))
    monkeypatch.setattr(openpyxl.Workbook, "save", locked)
    code, _, err = report()
    assert code == 2
    assert "close" in err.lower() and ".xlsx" in err


def test_the_history_sheet_lists_earlier_runs(workbook, report):
    from datetime import timedelta
    report(now=NOW - timedelta(hours=5))
    dates = [t for t in texts(workbook()["History"]) if t.startswith("2026-12-26")]
    assert len(dates) == 2


def test_text_formulas_do_not_depend_on_the_decimal_separator(workbook):
    # In a Portuguese Excel, TEXT(0.1,"0.0%") gives 1.0%: the dot in the format is not its decimal separator
    for sheet in workbook():
        for cell in (c for r in sheet.iter_rows() for c in r if c.data_type == "f"):
            assert not re.search(r'TEXT\([^"]*"[^"]*[.,][^"]*"', cell.value), (sheet.title, cell.coordinate, cell.value)


def test_company_sheet_shows_each_figure_with_its_tag_and_adds_up_with_formulas(workbook):
    sheet = workbook()["Company"]
    shown = texts(sheet)
    assert {"CashAndCashEquivalentsAtCarryingValue", "LongTermDebtAndCapitalLeaseObligations", "PaymentsToAcquirePropertyPlantAndEquipment", "0000092380-26-000100"} <= set(shown)
    row_of = lambda label: next(r[0].row for r in sheet.iter_rows(min_col=2) if r[0].value == label)
    for label in ("Cash and short-term investments", "Debt", "Free cash flow, last 12 months"):
        assert str(sheet[f"C{row_of(label)}"].value).startswith("="), label
    assert "Debt payment accelerated" in " ".join(shown) and "Results" in " ".join(shown)


def test_company_sheet_says_why_it_is_empty(workbook):
    good = Web()

    def web(url):
        if "sec.gov" in url:
            raise SourceUnavailable("Set SEC_CONTACT", None)
        return good(url)
    assert any("Set SEC_CONTACT" in t for t in texts(workbook(web=web)["Company"]))


def test_company_sheet_adds_up_spending_split_over_two_tags(workbook):
    good = Web()
    tags = {k: v for k, v in STANDARD.items() if k != "PaymentsToAcquirePropertyPlantAndEquipment"} | {"PaymentsForFlightEquipment": flow(40, 34, 30), "PaymentsToAcquireOtherProductiveAssets": flow(9, 6, 7)}
    sheet = workbook(web=lambda url: as_bytes(facts(**tags)) if "companyfacts" in url else good(url))["Company"]
    cell = {r[0].value: r[1] for r in sheet.iter_rows(min_col=2, max_col=3) if r[0].value}
    assert cell["Capital spending, last 12 months"].value.count("+") == 1
    assert {"PaymentsForFlightEquipment", "PaymentsToAcquireOtherProductiveAssets"} <= set(texts(sheet))


def test_the_reward_rate_is_an_input_with_its_source(workbook):
    book = workbook(web=Web(market=PAYS))
    rate = next(r for r in book["Inputs"].iter_rows(min_col=2, max_col=7) if r[0].value == "Holding reward rate, a year")
    assert rate[1].value == 0.05 and rate[1].font.color.rgb == BLUE and "change or stop" in rate[5].value
    assert any("docs.polymarket.com" in t for t in texts(book["Sources"]))
    assert "Verdict with holding rewards" in texts(book["Summary"])


@pytest.mark.parametrize("web, value, note", [(Web(), 0, "pays no holding rewards"), (Web(market=PAYS, rewards=None), "not known", "could not be read")])
def test_a_rate_that_is_zero_or_not_known_says_why(workbook, web, value, note):
    rate = next(r for r in workbook(web=web)["Inputs"].iter_rows(min_col=2, max_col=7) if r[0].value == "Holding reward rate, a year")
    assert rate[1].value == value and note in rate[5].value
