"""The whole report with Claude's four stages. Claude and the network are replaced."""
import json
import re

import pytest
from fake_claude import KEY, Scripted
from openpyxl import load_workbook
from test_html import Reader
from test_llm_filings import DEAL, PAGE
from test_polymarket import listing
from test_report import NOW, SLUG, Web, line

from cdspoly.llm.contract import EVENTS
from cdspoly.registry import load_registry

OPEN = "the market stays open until January 31, 2028"


def contract(kind="filing", company="Southwest", deadline="December 31, 2027, 11:59 PM ET", later=("yes", OPEN), **events):
    return dict(kind=kind, company=company, deadline=deadline, later=dict(answer=later[0], quote=later[1]), doubts=[],
                events={n: dict(zip(("answer", "quote"), events.get(n, ("unclear", "")))) for n in EVENTS})


GOOD = contract(chapter_11=("counts", "a qualifying filing for Southwest"), missed_payment=("does not count", "during the extension period described below"))
FACT = {"facts": [dict(event="new debt", summary="Signed a new term loan.", date="", quote=DEAL)]}
CASE = dict(for_yes=[dict(text="It borrowed more, and owes {{debt}}.", facts=["filing_1"])], for_no=[dict(text="CDS trades imply only {{credit_odds}}.", facts=["credit_odds"])],
            would_change=[dict(text="A CDS trade that matures near the cut-off.", facts=[])])


class Site(Web):
    def __call__(self, url):
        return PAGE if "/Archives/" in url and url.endswith(".htm") else super().__call__(url)


@pytest.fixture
def made(report, home):
    def make(server, *arguments, web=None, slug=SLUG, **options):
        code, out, err = report(slug, *arguments, web=web or Site(), claude=server, **options)
        page = home / "reports" / "2026-12-26" / f"{slug}.html"
        return code, out, err, Reader(page.read_text(encoding="utf-8")).text if page.exists() else ""
    return make


def scripted(**changes):
    return Scripted(**({"contract": GOOD, "filing": FACT, "narrative": CASE} | changes))


def test_all_four_parts_are_in_both_reports(made):
    server = scripted()
    code, out, _, page = made(server)
    assert code == 0
    for text in (" ".join(out.split()), page):
        assert "a qualifying filing for Southwest" in text                      # a term with its quote
        assert "Signed a new term loan." in text and "$2.6 billion" in text     # a filing fact with its quote
        assert "It borrowed more, and owes $5,887m." in text                    # the number is filled in by code
        assert "CDS trades imply only 1.68%." in text
        assert "A CDS trade that matures near the cut-off." in text
        assert "claude-haiku-5-5" in text
        assert "keyword only" not in text and "{{" not in text
    assert server.tasks.count("contract") == server.tasks.count("narrative") == 1


def test_what_the_narrative_was_told_comes_from_the_report(made):
    server = scripted()
    made(server)
    sent = server.asked[server.tasks.index("narrative")]["messages"][0]["content"]
    facts = {f["id"]: f for f in json.loads(re.search(r"\[.*\]", sent, re.S)[0])}
    assert facts["credit_odds"] == dict(id="credit_odds", what=facts["credit_odds"]["what"], value="1.68%", number=True, **{"points to": None})
    assert facts["market_bid"]["value"] == "10.0%" and "above" in facts["price_against_credit"]["value"]
    assert facts["filing_1"]["number"] is False and "Signed a new term loan." in facts["filing_1"]["value"]
    assert "covers" in facts["cash_against_debt_due"]["value"] and "negative" in facts["cash_flow_sign"]["value"]


def test_the_later_date_is_flagged_and_does_not_move_the_cutoff(made):
    _, out, _, page = made(scripted())
    assert "LATER_EVENTS_CAN_COUNT" in out and "31 Jan 2028" in " ".join(out.split()) and "LATER_EVENTS_CAN_COUNT" in page
    assert "370 days away" in out


def test_a_second_run_costs_nothing(made):
    server = scripted()
    first = made(server)[2]
    asked = len(server.asked)
    again = made(server)[2]
    assert len(server.asked) == asked
    assert "Claude cost $0.0" in first and "Claude cost $0.0000" in again


def test_a_rebuild_uses_the_saved_answers_and_says_the_same(made):
    live = made(scripted())[1]
    again = made(Scripted(), "--offline", "2026-12-26", web=lambda url: pytest.fail("used the network"))[1]
    assert again == live


def test_without_claude_the_report_uses_keywords_and_says_what_is_left_out(made):
    server = scripted()
    code, out, _, page = made(server, "--no-llm")
    assert code == 0 and server.asked == []
    assert "keyword only" in out and "CAN_BE_EXTENDED" in out
    assert "--no-llm" in line(out, "Missing. Claude") and "--no-llm" in page


def test_one_reason_is_said_once(made):
    server = Scripted(contract=(401, "bad key"))
    code, out, _, page = made(server)
    assert code == 0 and len(server.asked) == 1
    assert out.count("refused the key") == page.count("refused the key") == 1
    assert KEY not in out + page and "keyword only" in out


def test_a_part_that_failed_is_named_and_the_rest_stays(made):
    wrong = CASE | {"for_no": [dict(text="CDS trades imply only 1.68%.", facts=["credit_odds"])]}
    _, out, _, page = made(scripted(narrative=wrong))
    text = " ".join(out.split())
    assert "a qualifying filing for Southwest" in text and "case for and against" in text
    assert "failed the checks" in text and "imply only" not in text + page


def test_claude_and_the_registry_disagreeing_is_flagged(made):
    _, out, _, _ = made(scripted(contract=contract(kind="broad default")))
    assert "KIND_DIFFERS_FROM_RULES" in out and "Claude" in " ".join(out.split()).split("KIND_DIFFERS_FROM_RULES")[1][:120]


OTHER = "will-southwest-default-on-debt-by-december-31"
QUESTION, RULES = "Will Southwest default on debt by December 31?", "Southwest refers to Southwest Airlines Co. (NYSE: LUV). It must miss a payment by December 31, 2027."


def other(**changes):
    return Site(market=listing(slug=OTHER, question=QUESTION, description=RULES), **changes)


def test_a_market_only_claude_recognises_needs_a_person(made):
    server = scripted(contract=contract(kind="broad default", company="Southwest Airlines Co.", deadline="by December 31, 2027", later=("no", ""), missed_payment=("counts", "It must miss a payment")))
    code, out, err, _ = made(server, web=other(), slug=OTHER)
    assert (code, out) == (2, "") and "Claude" in err and "run.py" in err


def test_a_market_neither_recognises_is_refused(made):
    code, _, err, _ = made(scripted(contract=contract(kind="neither", company="", deadline="", later=("no", ""))), web=other(), slug=OTHER)
    assert code == 2 and "not about a company's bankruptcy or default" in err


def test_a_new_market_claude_says_is_something_else_needs_a_person(made):
    slug = "will-southwest-airlines-file-for-bankruptcy-by-june-30-2027"
    web = Site(market=listing(slug=slug, question="Will Southwest Airlines file for bankruptcy by June 30, 2027?", description=RULES))
    code, _, err, _ = made(scripted(contract=contract(kind="neither", company="", deadline="", later=("no", ""))), web=web, slug=slug)
    assert code == 2 and "Claude" in err


def test_the_workbook_holds_the_terms_the_filing_facts_and_the_case(made, home):
    made(scripted())
    book = load_workbook(home / "reports" / "2026-12-26" / f"{SLUG}.xlsx")
    words = lambda sheet: " | ".join(str(c.value) for row in book[sheet].iter_rows() for c in row if c.value is not None)
    assert "a qualifying filing for Southwest" in words("Contract") and "Unclear" in words("Contract")
    assert DEAL in words("Company")
    assert "It borrowed more, and owes $5,887m." in words("Case") and "claude-haiku-5-5" in words("Sources")
    assert "Not available" in " | ".join(str(c.value) for c in book["Case"]["B"]) or "Case for YES" in words("Case")


def test_text_from_claude_cannot_become_a_formula_or_markup(made, home):
    odd = CASE | {"would_change": [dict(text='=HYPERLINK("http://x") <b>now</b>', facts=[])]}
    *_, page = made(scripted(narrative=odd))
    assert "<b>now</b>" in page
    book = load_workbook(home / "reports" / "2026-12-26" / f"{SLUG}.xlsx")
    cell = next(c for row in book["Case"].iter_rows() for c in row if c.value and "HYPERLINK" in str(c.value))
    assert cell.data_type != "f"


def test_a_loosely_named_company_is_suggested_by_claude_and_confirmed_once(home, capsys):
    from cdspoly import ask
    slug = "will-southwest-file-for-bankruptcy-before-june"
    web = Site(market=listing(slug=slug, question="Will Southwest file for bankruptcy by June 30, 2027?", description="Southwest must file by June 30, 2027, 11:59 PM ET."))
    server = scripted(entity={"id": "92380"}, contract=contract(deadline="by June 30, 2027", later=("no", "")))
    typed = ["y", "n"]
    assert ask.main([slug], home=home, read=lambda prompt: typed.pop(0), fetch=web, clock=lambda: NOW, show_page=None, connect=server.connect, key=KEY) == 0
    out = capsys.readouterr().out
    assert "Claude picked SOUTHWEST AIRLINES CO" in out
    assert load_registry(home / "registry.yaml")[slug].company.cik == 92380


def test_the_page_cuts_filing_quotes_and_the_workbook_keeps_them(made, home):
    from cdspoly.llm.filings import extract
    long = " ".join(extract(PAGE).split())[:160].rsplit(" ", 1)[0]
    *_, page = made(scripted(filing={"facts": [dict(event="new debt", summary="Signed a new term loan.", date="", quote=long)]}))
    assert long[:60] in page and long[:120] not in page
    book = load_workbook(home / "reports" / "2026-12-26" / f"{SLUG}.xlsx")
    assert any(long in str(c.value) for row in book["Company"].iter_rows() for c in row)


def test_the_page_shows_five_filing_facts_and_counts_the_rest(made):
    facts = lambda n: {"facts": [dict(event="new debt", summary=f"Signed term loan {'abcdefgh'[k]}.", date="", quote=DEAL) for k in range(n)]}
    *_, page = made(scripted(filing=facts(3)))
    assert page.split("Case for YES")[0].count("Signed term loan") == 5 and "1 more fact in the workbook" in page       # two filings with three each


def test_contract_terms_start_the_second_sheet_only_when_claude_read_them(made, home):
    where = home / "reports" / "2026-12-26" / f"{SLUG}.html"
    made(scripted())
    assert '<div class="back">' in where.read_text(encoding="utf-8")
    made(scripted(), "--no-llm")
    assert '<div class="back">' not in where.read_text(encoding="utf-8")


def test_the_page_names_claudes_work_in_one_source(made, home):
    *_, page = made(scripted())
    sources = page.split("Sources")[-1]
    assert sources.count("claude-haiku-5-5") == 1
    for part in ("Contract terms", "8-K", "Case for and against", "2026-12-26 19:50 UTC"):
        assert part in sources


def test_the_later_date_is_flagged_when_the_quote_also_names_the_deadline(made):
    both = f"{OPEN}, 11:59 PM ET if, at December 31, 2027, 11:59 PM ET, Southwest has announced a decision to file"
    from test_terms import FILING
    web = Site(market=listing(description=FILING + "\n" + both + "."))
    _, out, _, _ = made(scripted(contract=contract(later=("yes", both))), web=web)
    assert "LATER_EVENTS_CAN_COUNT" in out and "up to 31 Jan 2028" in " ".join(out.split())
