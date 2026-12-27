"""The case for and against: words from Claude, every number from code."""
import pytest

from cdspoly.llm.narrative import Fact, Narrative, check, fill

FACTS = [Fact("cds_odds", "Odds implied by CDS", "1.68%", True), Fact("market_ask", "Polymarket ask", "10.8%", True), Fact("cash_test", "Cash against debt due", "Cash covers the debt due within a year")]


def point(text, *facts):
    return dict(text=text, facts=list(facts))


def said(*points, **others):
    base = dict(for_yes=[point("The CDS market still implies {{cds_odds}}.", "cds_odds")], for_no=[point("Cash covers what is due soon.", "cash_test")], would_change=[point("A CDS trade near the cut-off.")])
    return Narrative.model_validate(base | ({"for_yes": list(points)} if points else {}) | others)


def test_numbers_come_from_the_facts():
    assert check(said(), FACTS) is None
    assert fill("CDS odds are {{cds_odds}}, against {{ market_ask }}.", FACTS) == "CDS odds are 1.68%, against 10.8%."


@pytest.mark.parametrize("text, problem", [("Odds are 2% on {{cds_odds}}.", "number"), ("Debt has doubled, see {{cds_odds}}.", "number"), ("It owes three billion.", "number"), ("It fell by half.", "number"),
                                           ("See {{debt}}.", "debt"), ("See {{cash_test}}.", "cash_test"), ("See {market_ask}.", "brackets"), ("", "empty")])
def test_what_is_refused(text, problem):
    assert problem in check(said(point(text, "cds_odds")), FACTS)


def test_every_point_rests_on_a_known_fact():
    assert "no fact" in check(said(point("The company is weak.")), FACTS)
    assert "rating" in check(said(point("The company is weak.", "rating")), FACTS)


def test_what_would_change_the_view_needs_no_fact_but_no_numbers_either():
    assert "number" in check(said(would_change=[point("A CDS trade within 90 days.")]), FACTS)


@pytest.mark.parametrize("empty", ["for_yes", "for_no"])
def test_both_sides_are_needed(empty):
    assert empty in check(said(**{empty: []}), FACTS)


def test_too_many_points_are_refused():
    assert "at most" in check(said(*[point("See {{cds_odds}}.", "cds_odds")] * 5), FACTS)


@pytest.mark.parametrize("word", ["one", "first", "second-lien", "often", "someone", "quarterly", "tent"])
def test_ordinary_words_are_not_numbers(word):
    assert check(said(point(f"A {word} reason.", "cds_odds")), FACTS) is None


SIDED = FACTS + [Fact("secured", "Weakness", "The odds are probably too low", points_to="yes"), Fact("premium", "What CDS odds hold", "They overstate", points_to="no")]


def test_a_point_may_not_rest_only_on_facts_for_the_other_side():
    said_no = lambda *facts: check(said(for_no=[point("The bond is secured, so the odds are too high.", *facts)]), SIDED)
    assert "secured" in said_no("secured", "cds_odds") and "for_no" in said_no("secured", "cds_odds")
    assert said_no("secured", "premium") is None            # both sides weighed in one sentence
    assert "premium" in check(said(point("They overstate.", "premium")), SIDED)
    assert check(said(would_change=[point("Another bond.", "secured", "premium")]), SIDED) is None


def test_every_problem_is_named_with_its_sentence():
    found = check(said(point("It fell for six months.", "cds_odds"), point("See {{debt}}.", "cds_odds")), FACTS)
    assert "It fell for six months." in found and "six" in found and "debt" in found


@pytest.mark.parametrize("name", ["Chapter 11", "Chapter 7", "8-K", "10-Q", "10-K"])
def test_names_that_hold_a_number_are_allowed(name):
    assert check(said(point(f"A {name} would tell.", "cds_odds")), FACTS) is None
