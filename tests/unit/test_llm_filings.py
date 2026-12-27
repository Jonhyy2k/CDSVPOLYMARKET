"""Facts from 8-Ks: the part that is sent, and the checks on what comes back."""
from datetime import date

import pytest
from fake_claude import KEY, Server

from cdspoly.llm import filings
from cdspoly.llm.client import Claude, Settings
from cdspoly.llm.filings import Facts, check, extract
from cdspoly.sources.edgar import Filing
from cdspoly.store import History

PAGE = b"""<?xml version='1.0' encoding='ASCII'?>
<html><head><title>8-K</title><style>p {color: red}</style></head><body><ix:header><ix:hidden>0000092380</ix:hidden></ix:header>
<p>UNITED STATES SECURITIES AND EXCHANGE COMMISSION</p><p>Check the box below if Item 1.01 applies.</p>
<p><b>I</b><b>tem 1.01</b> Entry into a Material Definitive Agreement.</p>
<p>On December&#160;14, 2026, the Company entered into a <i>delayed draw</i> term loan facility of up to $2.6&#160;billion.</p>
<table><tr><td>Lender</td><td>Bank &amp; Co</td></tr></table>
<p>Item 2.03 Creation of a Direct Financial Obligation.</p><p>The information in Item 1.01 is incorporated by reference.</p>
<p>Item 9.01 Financial Statements and Exhibits.</p><p>Exhibit 99.1 Press release</p></body></html>"""
FILING = Filing("8-K", date(2026, 12, 14), "0000092380-26-000001", "https://www.sec.gov/x.htm", (("1.01", "Agreement signed"),))
DEAL = "the Company entered into a delayed draw term loan facility of up to $2.6 billion"


def fact(**changes):
    return dict(event="new debt", summary="Signed a new term loan.", date="On December 14, 2026", quote=DEAL) | changes


def problem(**changes):
    return check(Facts.model_validate({"facts": [fact(**changes)]}), extract(PAGE), FILING.filed)


def test_only_the_items_are_sent_without_cover_page_exhibits_or_code():
    text = extract(PAGE)
    assert text.startswith("Item 1.01 Entry into a Material Definitive Agreement.")
    assert DEAL in text and "Lender Bank & Co" in text and "Item 2.03 Creation" in text
    assert not any(words in text for words in ("SECURITIES AND EXCHANGE", "Exhibit 99.1", "color", "0000092380", "Check the box"))


def test_a_page_without_items_gives_nothing():
    assert extract(b"<html><p>Not found</p></html>") is None


def test_a_very_long_filing_is_cut_at_a_line_and_says_so():
    page = PAGE.replace(b"<p>Item 2.03", b"<p>Filler words here.</p>" * 5000 + b"<p>Item 2.03")
    text = extract(page)
    assert len(text) <= filings.LONGEST + 60 and text.endswith("here.\n[The filing continues.]")


def test_a_fact_with_a_quote_from_the_filing_passes():
    assert problem() is None


@pytest.mark.parametrize("changes, said", [(dict(quote="the Company borrowed $2.6 billion"), "word for word"), (dict(date="On December 15, 2026"), "word for word"),
                                           (dict(date="December"), "no date"), (dict(date="the Company"), "no date"), (dict(summary="Signed a $2.6 billion loan."), "number"),
                                           (dict(summary="Borrowed two billion dollars."), "number"), (dict(summary=""), "summary")])
def test_what_is_refused(changes, said):
    assert said in problem(**changes)


def test_a_date_may_be_left_out():
    assert problem(date="") is None


def test_a_date_after_the_filing_is_refused():
    late = extract(PAGE.replace(b"facility of", b"facility maturing December 14, 2031 of"))
    assert "after" in check(Facts.model_validate({"facts": [fact(quote="term loan facility maturing December 14, 2031", date="December 14, 2031")]}), late, FILING.filed)


def test_nothing_worth_reporting_is_an_answer():
    assert check(Facts(facts=[]), extract(PAGE), FILING.filed) is None


def make(tmp_path, *answers):
    server = Server(*answers)
    prices = {"h": (0.1, 0.5), "s": (2.0, 10.0)}
    return server, Claude(Settings("h", "s", 0.10, 100_000, prices), History(tmp_path / "db"), KEY, connect=server.connect)


def test_each_filing_is_read_and_failures_are_named(tmp_path):
    server, claude = make(tmp_path, {"facts": [fact()]})
    other = Filing("8-K", date(2026, 11, 2), "0000092380-26-000002", "https://www.sec.gov/y.htm", (("1.01", "Agreement signed"),))
    found, missing = filings.read(claude, [FILING, other], lambda f: PAGE if f is FILING else None)
    (event,), = [found]
    assert (event.filing, event.fact.event, event.day) == (FILING, "new debt", date(2026, 12, 14))
    assert event.answer.model == "h"
    assert len(missing) == 1 and "2 Nov 2026" in missing[0]


def test_only_the_latest_watched_filings_are_read_and_the_rest_are_named(tmp_path):
    server, claude = make(tmp_path, *[{"facts": []}] * 9)
    many = [Filing("8-K", date(2026, 12, 20 - n), f"0000092380-26-{n:06}", "u", (("1.01", "Agreement signed"),)) for n in range(7)]
    pages = {f.accession: PAGE.replace(b"$2.6", f"${n}.6".encode()) for n, f in enumerate(many)}
    _, missing = filings.read(claude, many, lambda f: pages[f.accession])
    assert len(server.asked) == filings.MOST
    assert any("2 older" in m for m in missing)


def test_every_problem_is_named_at_once():
    said = check(Facts.model_validate({"facts": [fact(summary="Borrowed for the 2028 notes."), fact(quote="not there")]}), extract(PAGE), FILING.filed)
    assert "2028" in said and "Borrowed for the 2028 notes." in said and "not there" in said
