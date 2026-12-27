"""run.py as João uses it: typed answers in, report out. Only the keyboard, the network and the browser are replaced."""

import pytest
from test_identify import OPENAI
from test_polymarket import listing
from test_report import NEW, NOW, Web, rivian

from cdspoly import ask
from cdspoly.registry import load_registry


@pytest.fixture
def session(home, capsys):
    def run(*answers, web=None, arguments=()):
        left, opened = list(answers), []

        def answer(prompt):
            print(prompt)
            if not left:
                pytest.fail(f"asked more than expected: {prompt}")
            return left.pop(0)
        code = ask.main(list(arguments), home=home, read=answer, fetch=web or rivian(), clock=lambda: NOW, show_page=opened.append)
        assert left == []
        out, err = capsys.readouterr()
        return code, out + err, opened
    return run


def private(**changes):
    slug = "will-openai-announce-bankruptcy-before-2027"
    return Web(market=listing(slug=slug, question="Will OpenAI announce bankruptcy before 2027?", description=OPENAI + " by December 31, 2026, 11:59 PM ET."), trades=[], **changes)


def test_a_new_market_is_shown_confirmed_once_and_reported(session, home):
    code, text, opened = session(NEW, "y", "n", "")
    assert code == 0
    assert "Rivian Automotive (CIK 1874178)" in text and "RIVIAN AUTOMOTIVE INC." in text
    assert "VERDICT" in text and "NOT_CONFIRMED" not in text
    assert load_registry(home / "registry.yaml")[NEW].confirmed
    assert opened == []


def test_a_confirmed_market_is_not_asked_about_again(session):
    session(NEW, "y", "n", "")
    assert session("555", "n", "")[0] == 0


def test_the_page_opens_when_asked(session, home):
    _, _, opened = session(NEW, "y", "y", "")
    assert opened == [home / "reports" / "2026-12-26" / f"{NEW}.html"]


def test_saying_no_saves_and_reports_nothing(session, home):
    before = (home / "registry.yaml").read_bytes()
    _, text, _ = session(NEW, "n", "")
    assert "Nothing was saved" in text and "VERDICT" not in text
    assert (home / "registry.yaml").read_bytes() == before
    assert not (home / "reports").exists()


def test_a_private_company_can_be_confirmed_as_american(session, home):
    code, text, _ = session("will-openai-announce-bankruptcy-before-2027", "y", "y", "n", "", web=private())
    company = load_registry(home / "registry.yaml")["will-openai-announce-bankruptcy-before-2027"].company
    assert (code, company.cik, company.us) == (0, None, True)
    assert "NO VERDICT" in text and "CIK None" not in text


def test_a_company_that_is_not_american_is_refused_after_asking(session, home):
    _, text, _ = session("will-openai-announce-bankruptcy-before-2027", "y", "n", "", web=private())
    assert "not a US company" in text
    assert "openai" not in (home / "registry.yaml").read_text(encoding="utf-8")


def test_the_right_company_can_be_typed_as_a_ticker(session, home):
    slug = "will-rivian-announce-bankruptcy-before-2027"
    vague = rivian(market=listing(slug=slug, question="Will the truck maker file for bankruptcy by June 30, 2027?", description="Yes on a bankruptcy filing."))
    _, text, _ = session(slug, "ZZZZ", "RIVN", "y", "n", "", web=vague)
    assert "No company" in text
    assert load_registry(home / "registry.yaml")[slug].company.cik == 1874178


def test_a_listed_but_unconfirmed_market_is_confirmed_in_place(session, home):
    slug = "will-southwest-default-before-2028"
    from test_terms import BROAD
    session(slug, "y", "n", "", web=Web(market=listing(slug=slug, question="Will Southwest default before 2028?", description=BROAD)))
    assert load_registry(home / "registry.yaml")[slug].confirmed


def test_an_event_with_several_markets_offers_a_numbered_list(session):
    good = rivian()

    def web(url):
        if "events?slug=carmakers" in url:
            import json
            return json.dumps([{"markets": [listing(slug="will-lucid", question="Will Lucid announce bankruptcy before 2027?"), good.market]}]).encode()
        return good(url)
    code, text, _ = session("https://polymarket.com/event/carmakers", "7", "2", "y", "n", "", web=web)
    assert "1  Will Lucid" in text and "2  Will Rivian" in text
    assert "Rivian Automotive (CIK 1874178)" in text


def test_a_mistake_is_explained_and_the_next_market_can_be_typed(session):
    code, text, _ = session("two words", "no-such-market", "")
    assert code == 0
    assert "not a market address" in text and "no market for" in text


def test_a_market_given_on_the_command_line_runs_once(session):
    assert session("y", "n", arguments=[NEW])[0] == 0


def test_closing_the_input_ends_quietly(home):
    def closed(prompt):
        raise EOFError
    assert ask.main([], home=home, read=closed, fetch=rivian(), clock=lambda: NOW, show_page=None) == 0


def test_the_same_doubt_is_not_said_twice(session):
    _, text, _ = session("will-openai-announce-bankruptcy-before-2027", "n", "", web=private())
    assert text.count("is not in the SEC's list") == 1


# ---------- confirming many at once ----------
def confirmed(home):
    return {slug for slug, e in load_registry(home / "registry.yaml").items() if e.confirmed}


def three_open(home):
    path = home / "registry.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace("confirmed: true", "confirmed: false"), encoding="utf-8")


def test_all_listed_markets_can_be_confirmed_together(session, home):
    three_open(home)
    _, text, _ = session("y", arguments=["confirm"])
    assert "Southwest Airlines (CIK 92380)" in text and "31 Dec 2027" in text and "will-southwest-default-before-2028" in text
    assert len(confirmed(home)) == 2                    # the company outside the US is not offered


def test_the_ones_that_look_wrong_can_be_left_out(session, home):
    three_open(home)
    session("9", "2", arguments=["confirm"])
    assert len(confirmed(home)) == 1


def test_enter_confirms_nothing(session, home):
    three_open(home)
    session("", arguments=["confirm"])
    assert confirmed(home) == set()


def test_there_may_be_nothing_to_confirm(session, home):
    session("y", arguments=["confirm"])
    assert "Nothing left to confirm" in session(arguments=["confirm"])[1]


# ---------- the state of the daily log ----------
def logged_on(home, day):
    from datetime import date

    from cdspoly.store import History
    with History(home / "data" / "cdspoly.sqlite")._open() as db:
        db.execute("insert into log values (?, 'x', 1, 'm')", (date.fromisoformat(day).isoformat(),))


def test_a_log_that_stopped_is_mentioned(session, home):
    logged_on(home, "2026-12-22")
    assert "daily log last ran for 22 Dec 2026" in session("")[1]


def test_a_log_that_is_up_to_date_is_not_mentioned(session, home):
    logged_on(home, "2026-12-25")
    assert "daily log" not in session("")[1]


def test_a_log_never_started_is_not_mentioned(session):
    assert "daily log" not in session("")[1]
