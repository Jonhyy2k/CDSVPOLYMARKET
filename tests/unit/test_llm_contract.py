"""Contract terms from Claude: every quote must be in the rules, and dates are read from quotes by code."""
from datetime import date

import pytest
from test_terms import FILING

from cdspoly.llm import contract
from cdspoly.llm.checks import find_quote, read_date
from cdspoly.llm.contract import EVENTS, Contract, check

QUESTION = "Will Southwest Airlines file for bankruptcy by December 31, 2027?"
END = date(2027, 12, 31)
RULES = """This market will resolve to “Yes” if Southwest files for Chapter 11 by December 31, 2027, 11:59 PM ET, or during the extension period.
An announcement alone does not count. However, the market stays open until January 31, 2028 if a decision to file was announced.
A debt default does not count.

Southwest refers to Southwest Airlines Co. (NYSE: LUV)."""


def filled(**changes):
    """A Contract with every event unclear but the ones given as name=(answer, quote)."""
    events = {name: dict(answer="unclear", quote="") for name in EVENTS}
    base = dict(kind="filing", company="Southwest Airlines Co.", deadline="by December 31, 2027, 11:59 PM ET",
                later=dict(answer="yes", quote="the market stays open until January 31, 2028"), events=events, doubts=[])
    for name, (answer, quote) in changes.pop("events", {}).items():
        events[name] = dict(answer=answer, quote=quote)
    return Contract.model_validate(base | changes)


def problem(**changes):
    return check(filled(**changes), QUESTION, RULES, END)


def test_an_answer_with_quotes_from_the_rules_passes():
    assert problem(events={"chapter_11": ("counts", "files for Chapter 11"), "missed_payment": ("does not count", "A debt default does not count.")}) is None


def test_a_quote_that_is_not_in_the_rules_is_named():
    said = problem(events={"missed_payment": ("does not count", "A missed payment does not count.")})
    assert "missed_payment" in said and "A missed payment does not count." in said


def test_an_answer_without_a_quote_is_refused():
    assert "chapter_11" in problem(events={"chapter_11": ("counts", "")})


@pytest.mark.parametrize("quote", ['resolve to "Yes" if', "resolve to “Yes”\nif Southwest", "resolve  to 'Yes'  if"])
def test_curly_quotes_and_line_breaks_do_not_matter(quote):
    assert find_quote(quote, RULES)


@pytest.mark.parametrize("quote", ["a debt default does not count", "A debt default does count.", "Southwest ... Chapter 11", "", "  "])
def test_any_other_difference_does(quote):
    assert not find_quote(quote, RULES)


def test_a_quote_may_come_from_the_question():
    assert problem(deadline="by December 31, 2027?") is None


def test_the_company_must_be_as_written():
    assert "company" in problem(company="Southwest Airlines Company")


@pytest.mark.parametrize("quote, end, expected", [
    ("by December 31, 2027, 11:59 PM ET", END, date(2027, 12, 31)), ("before 2028", END, date(2027, 12, 31)), ("by January 31", date(2026, 1, 31), date(2026, 1, 31)),
    ("between February 21, and May 31, 2025", date(2025, 5, 31), date(2025, 5, 31)), ("before June", date(2025, 5, 31), date(2025, 5, 31)),
    ("by the listed date", END, None), ("by February 30, 2027", END, None), ("in 2023", date(2023, 12, 31), date(2023, 12, 31))])
def test_dates_are_read_from_quotes_by_code(quote, end, expected):
    assert read_date(quote, end) == expected


def test_a_deadline_without_a_date_is_refused():
    assert "deadline" in problem(deadline="during the extension period")


def test_a_later_date_is_needed_when_the_deadline_can_move():
    assert "later" in problem(later=dict(answer="yes", quote="during the extension period"))
    assert problem(later=dict(answer="no", quote="")) is None


def test_open_points_may_not_hold_numbers_the_model_typed():
    assert problem(doubts=[dict(point="It is not said who decides.", quote="An announcement alone does not count.")]) is None
    assert "doubts" in problem(doubts=[dict(point="The market may run 31 days longer.", quote="An announcement alone does not count.")])


def test_a_market_about_something_else_needs_nothing_more():
    other = filled(kind="neither", company="", deadline="")
    assert check(other, "Will it rain?", "It must rain.", END) is None


def test_the_rules_and_the_question_are_sent():
    seen = {}

    class Claude:
        def ask(self, task, instructions, text, shape, check, **how):
            seen.update(text=text, shape=shape)
            return "answer"
    assert contract.read(Claude(), QUESTION, FILING, END) == "answer"
    assert QUESTION in seen["text"] and FILING.strip()[:80] in seen["text"] and seen["shape"] is Contract


@pytest.mark.parametrize("quote, expected", [
    ("the market stays open until January 31, 2028, 11:59 PM ET if, at December 31, 2027, 11:59 PM ET, it has announced a decision", date(2028, 1, 31)),
    ("if announced by December 31, 2027, it stays open until January 31, 2028", date(2028, 1, 31)),
    ("if public within 30 days after December 31, 2027", date(2027, 12, 31)),
    ("it stays open for a while", None),
])
def test_the_later_date_is_the_latest_one_in_the_quote(quote, expected):
    """A sentence about extra time often names the deadline too, before or after the date that matters."""
    from cdspoly.llm.checks import latest_date
    assert latest_date(quote, date(2027, 12, 31)) == expected
