from datetime import date

import pytest
from sec_pages import FILINGS, INSTANCE, OWN, STANDARD, as_bytes, fact, facts, flow, submissions

from cdspoly import http
from cdspoly.sources import edgar

ASOF = date(2026, 12, 26)


def read(asof=ASOF, **changes):
    tags = {k: v for k, v in {**STANDARD, **changes}.items() if v}
    return edgar.read_facts(as_bytes(facts(**tags)), asof)


# ---------- balance sheet ----------
def test_latest_balance_with_its_tag_and_filing():
    cash = read()["cash"]
    assert (cash.value, cash.end, cash.tag) == (2_500_000_000, date(2026, 9, 30), "CashAndCashEquivalentsAtCarryingValue")
    assert (cash.form, cash.filed, cash.accession) == ("10-Q", date(2026, 10, 28), "0000092380-26-000100")


def test_debt_due_within_a_year_and_later_come_from_the_same_pair_of_tags():
    # the plain long-term debt tags leave out finance leases, so mixing the pairs would miscount
    found = read(LongTermDebtNoncurrent=[fact(1, "2026-09-30")])
    assert (found["debt_due"].value, found["debt_later"].value) == (2_153_000_000, 3_734_000_000)
    assert found["debt_later"].tag == "LongTermDebtAndCapitalLeaseObligations"


def test_another_pair_is_used_when_the_first_is_incomplete():
    found = read(LongTermDebtAndCapitalLeaseObligations=None, LongTermDebtCurrent=[fact(10, "2026-09-30")], LongTermDebtNoncurrent=[fact(90, "2026-09-30")])
    assert (found["debt_due"].value, found["debt_later"].value) == (10, 90)


def test_a_tag_the_company_stopped_using_is_not_mistaken_for_today():
    found = read(ShortTermInvestments=[fact(5, "2019-12-31", filed="2020-02-01")], MarketableSecuritiesCurrent=[fact(700, "2026-09-30")])
    assert (found["investments"].value, found["investments"].tag) == (700, "MarketableSecuritiesCurrent")


def test_a_figure_older_than_the_last_balance_sheet_is_missing():
    assert "investments" not in read(ShortTermInvestments=[fact(5, "2025-12-31", filed="2026-02-05")])


def test_a_restated_figure_replaces_the_first_one():
    cash = [fact(2_500_000_000, "2026-09-30"), fact(2_400_000_000, "2026-09-30", form="10-Q/A", filed="2026-11-15")]
    assert read(CashAndCashEquivalentsAtCarryingValue=cash)["cash"].value == 2_400_000_000


def test_filings_after_the_report_date_are_ignored():
    cash = [fact(1, "2026-06-30", filed="2026-07-28"), fact(2, "2026-09-30", filed="2026-10-28")]
    assert read(asof=date(2026, 9, 1), CashAndCashEquivalentsAtCarryingValue=cash)["cash"].value == 1


# ---------- last twelve months ----------
def test_twelve_months_is_the_year_plus_this_year_to_date_less_last_year_to_date():
    cash_flow = read()["cash_flow"]
    assert cash_flow.value == 1_800_000_000 + 1_900_000_000 - 1_500_000_000
    assert [(p.value, p.end, p.accession) for p in cash_flow.parts] == [
        (1_800_000_000, date(2025, 12, 31), "0000092380-26-000010"), (1_900_000_000, date(2026, 9, 30), "0000092380-26-000100"), (1_500_000_000, date(2025, 9, 30), "0000092380-26-000100")]
    assert (cash_flow.start, cash_flow.end) == (date(2025, 10, 1), date(2026, 9, 30))


def test_a_full_year_needs_no_adding_up():
    year = [fact(500, "2026-09-30", "2025-10-01", "10-K")]
    found = read(NetCashProvidedByUsedInOperatingActivities=year)["cash_flow"]
    assert (found.value, found.parts) == (500, ())


def test_twelve_months_is_missing_when_a_piece_is_missing():
    assert "cash_flow" not in read(NetCashProvidedByUsedInOperatingActivities=flow(1, 2, 3)[:2])


def test_a_single_quarter_is_not_mistaken_for_the_year_to_date():
    rows = flow(1000, 900, 700) + [fact(300, "2026-09-30", "2026-07-01")]
    assert read(NetCashProvidedByUsedInOperatingActivities=rows)["cash_flow"].value == 1200


def test_southwest_capital_spending_under_the_tag_it_uses_today():
    # as published: the usual tag stops in 2013
    old = [fact(1_447_000_000, "2013-12-31", "2013-01-01", "10-K", "2014-02-04")]
    found = read(PaymentsToAcquirePropertyPlantAndEquipment=old, PaymentsToAcquireProductiveAssets=flow(2_600_000_000, 2_454_000_000, 1_900_000_000))["capital_spending"]
    assert (found.value, found.tag) == (3_154_000_000, "PaymentsToAcquireProductiveAssets")


def test_coreweave_twelve_months_uses_the_restated_year_ago_figure():
    # as published: 1,499,051,000 in the 2025 filing, 1,499,000,000 in the 2026 one
    rows = [fact(1_499_051_000, "2025-09-30", "2025-01-01", filed="2025-11-13"), fact(1_499_000_000, "2025-09-30", "2025-01-01", filed="2026-11-12"),
            fact(3_058_000_000, "2025-12-31", "2025-01-01", "10-K", "2026-03-02"), fact(5_638_000_000, "2026-09-30", "2026-01-01", filed="2026-11-12")]
    assert read(NetCashProvidedByUsedInOperatingActivities=rows)["cash_flow"].value == 7_197_000_000


# ---------- debt ----------
def test_short_term_borrowings_are_a_separate_figure():
    assert read(CommercialPaper=[fact(50, "2026-09-30")])["short_debt"].value == 50


def test_short_term_borrowings_are_not_counted_twice():
    found = read(LongTermDebtAndCapitalLeaseObligationsCurrent=None, DebtCurrent=[fact(200, "2026-09-30")], CommercialPaper=[fact(50, "2026-09-30")])
    assert found["debt_due"].value == 200 and "short_debt" not in found


def test_american_fuel_financing_is_short_term_debt():
    found = edgar.Accounts(read(LongTermDebtAndCapitalLeaseObligationsCurrent=[fact(3_692_000_000, "2026-09-30")], LongTermDebtAndCapitalLeaseObligations=[fact(25_943_000_000, "2026-09-30")],
                                ShortTermBankLoansAndNotesPayable=[fact(933_000_000, "2026-09-30")]), None, [])
    assert (found.debt_due, found.debt) == (4_625_000_000, 30_568_000_000)


def test_oracle_notes_payable_already_hold_its_commercial_paper():
    found = edgar.Accounts(read(LongTermDebtAndCapitalLeaseObligationsCurrent=None, LongTermDebtAndCapitalLeaseObligations=None, CommercialPaper=[fact(1, "2026-09-30")],
                                NotesPayableCurrent=[fact(9_924_000_000, "2026-09-30")], LongTermNotesAndLoans=[fact(124_927_000_000, "2026-09-30")]), None, [])
    assert (found.debt_due, found.debt) == (9_924_000_000, 134_851_000_000)


def test_delta_capital_spending_is_two_lines_added_up():
    planes, ground = flow(4_000_000_000, 3_444_000_000, 3_000_000_000), flow(900_000_000, 627_000_000, 700_000_000)
    found = read(PaymentsToAcquirePropertyPlantAndEquipment=None, PaymentsForFlightEquipment=planes, PaymentsToAcquireOtherProductiveAssets=ground)["capital_spending"]
    assert found.value == 4_444_000_000 + 827_000_000
    assert found.tag == "PaymentsForFlightEquipment + PaymentsToAcquireOtherProductiveAssets"
    assert [p.value for p in found.parts] == [4_444_000_000, 827_000_000] and len(found.parts[0].parts) == 3
    assert "capital_spending" not in read(PaymentsToAcquirePropertyPlantAndEquipment=None, PaymentsForFlightEquipment=planes)


def test_nvidia_marketable_debt_securities_count_as_short_term_investments():
    assert read(ShortTermInvestments=None, DebtSecuritiesCurrent=[fact(24_423_000_000, "2026-09-30")])["investments"].value == 24_423_000_000


STOPPED = dict(LongTermDebtAndCapitalLeaseObligationsCurrent=None, LongTermDebtAndCapitalLeaseObligations=None,
               LongTermDebtCurrent=[fact(7_547_000_000, "2026-03-31")], LongTermDebtNoncurrent=[fact(17_312_000_000, "2026-03-31")])


def test_coreweave_debt_from_march_is_not_shown_as_september():
    assert not {"debt_due", "debt_later"} & set(read(**STOPPED))


def test_debt_under_the_companys_own_tags_comes_from_the_filing():
    found = edgar.read_own(INSTANCE, OWN, date(2026, 9, 30), "10-Q", date(2026, 11, 12), "0001769628-26-000465")
    assert found["debt_due"].value == 9_183_000_000 + 1_389_000_000                 # not the part held under one kind of note, nor last year's
    assert found["debt_later"].value == 32_417_000_000 + 3_884_000_000
    assert found["debt_due"].tag == "RecourseDebtCurrent + NonRecourseDebtCurrent"
    assert [(p.tag, p.value) for p in found["debt_due"].parts] == [("RecourseDebtCurrent", 9_183_000_000), ("NonRecourseDebtCurrent", 1_389_000_000)]


def test_debt_is_missing_when_one_of_its_own_tags_is_gone():
    assert "debt_due" not in edgar.read_own(INSTANCE.replace(b"crwv:NonRecourseDebtCurrent", b"crwv:Renamed"), OWN, date(2026, 9, 30), "10-Q", date(2026, 11, 12), "x")


def test_a_filing_with_xml_entities_is_refused():
    with pytest.raises(ValueError):
        edgar.read_own(b'<!DOCTYPE x [<!ENTITY a "b">]>' + INSTANCE, OWN, date(2026, 9, 30), "10-Q", date(2026, 11, 12), "x")


def test_address_of_the_filing_data_behind_a_balance_sheet():
    page = submissions(("8-K", "2026-12-01", "2.02"), ("10-Q", "2026-09-30", ""))
    page["filings"]["recent"]["primaryDocument"][1] = "crwv-20260930.htm"
    found = edgar.instance_of(as_bytes(page), 1769628, date(2026, 9, 30))
    assert found.url == "https://www.sec.gov/Archives/edgar/data/1769628/000009238026000001/crwv-20260930_htm.xml"
    assert edgar.instance_of(as_bytes(page), 1769628, date(2026, 6, 30)) is None


# ---------- filings ----------
def test_recent_8ks_with_what_their_items_mean():
    found = edgar.read_filings(as_bytes(FILINGS), 92380, ASOF, days=180)
    assert [f.filed for f in found] == [date(2026, 12, 1), date(2026, 10, 27), date(2026, 10, 20)]
    assert found[0].items == (("2.04", "Debt payment accelerated"), ("9.01", "Exhibits"))
    assert [f.watch for f in found] == [True, True, False]
    assert found[0].url == "https://www.sec.gov/Archives/edgar/data/92380/000009238026000000/doc0.htm"


def test_an_unknown_item_is_shown_as_it_is():
    found, = edgar.read_filings(as_bytes(submissions(("8-K", "2026-12-01", "6.99"))), 92380, ASOF, days=180)
    assert found.items == (("6.99", "Other"),)


# ---------- who sees the contact ----------
CONTACT = "Test Person test@example.com"


@pytest.mark.parametrize("url", ["https://data.sec.gov/submissions/CIK1.json", "https://www.sec.gov/files/x.json"])
def test_the_contact_goes_to_the_sec(url):
    assert http.client_name(url, CONTACT) == CONTACT


@pytest.mark.parametrize("url", ["https://clob.polymarket.com/book", "https://sec.gov.example.com/x", "https://notsec.gov/x", "https://example.com/?a=data.sec.gov"])
def test_the_contact_goes_nowhere_else(url):
    assert http.client_name(url, CONTACT) == http.GENERIC


@pytest.mark.parametrize("contact", [None, "", "no address"])
def test_without_a_contact_the_sec_is_not_asked(contact):
    with pytest.raises(http.SourceUnavailable, match="SEC_CONTACT"):
        http.client_name("https://data.sec.gov/x", contact)


def test_a_redirect_to_another_site_is_refused(monkeypatch):
    import http.server
    import threading

    class Redirect(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", f"http://localhost:{self.server.server_port}/elsewhere")
            self.end_headers()

        def log_message(self, *args):
            pass

    from cdspoly.http import SourceUnavailable, download
    server = http.server.HTTPServer(("127.0.0.1", 0), Redirect)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with pytest.raises(SourceUnavailable, match="another site"):
            download(f"http://127.0.0.1:{server.server_port}/start")
    finally:
        server.shutdown()
        server.server_close()


def test_the_contact_is_read_from_the_environment_or_the_env_file(tmp_path, monkeypatch):
    monkeypatch.delenv("SEC_CONTACT", raising=False)
    assert http.read_contact(tmp_path) is None
    (tmp_path / ".env").write_text("# note\nOTHER=1\nSEC_CONTACT=João Test test@example.com\n", encoding="utf-8")
    assert http.read_contact(tmp_path) == "João Test test@example.com"
    monkeypatch.setenv("SEC_CONTACT", CONTACT)
    assert http.read_contact(tmp_path) == CONTACT


# ---------- companies outside the first fourteen ----------
def only(**tags):
    return edgar.read_facts(as_bytes(facts(**tags)), ASOF)


def test_applied_digital_reports_its_debt_as_notes():
    found = only(NotesPayableCurrent=[fact(112_645_000, "2026-08-31")], LongTermNotesPayable=[fact(6_263_947_000, "2026-08-31")], ShortTermBorrowings=[fact(5, "2026-08-31")])
    assert (found["debt_due"].value, found["debt_later"].value) == (112_645_000, 6_263_947_000)
    assert "short_debt" not in found


def test_a_balance_sheet_with_only_long_term_debt_shows_that_part():
    # Rivian, 30 September 2026: one line of long-term debt, and none due within a year
    found = only(CashAndCashEquivalentsAtCarryingValue=[fact(3_509_000_000, "2026-09-30")], LongTermDebtNoncurrent=[fact(4_446_000_000, "2026-09-30")],
                 LongTermDebtCurrent=[fact(0, "2024-06-30")])
    assert found["debt_later"].value == 4_446_000_000
    assert "debt_due" not in found
    assert edgar.Accounts(found, [], []).debt is None       # a part is never shown as the whole


def test_two_halves_that_do_not_belong_together_are_not_used():
    found = only(DebtCurrent=[fact(1, "2026-09-30")], LongTermNotesPayable=[fact(2, "2026-09-30")])
    assert not {"debt_due", "debt_later"} & set(found)
