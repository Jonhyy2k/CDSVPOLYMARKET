"""The facts given to Claude for the case for and against: code compares, and says which way each fact points."""
from datetime import date
from types import SimpleNamespace as Thing

import pytest

from cdspoly import facts
from cdspoly.llm.checks import number_in


def result(bid=0.10, ask=0.108, odds=0.0168, flags=("TENOR_MISMATCH",), kind="filing", cash=100e6, due=50e6, flow=-10e6, events=()):
    method = Thing(name="CDS trades", grade="B", detail="5 trades", flags=flags, settled=True, odds={0.2: odds * 0.8, 0.4: odds, 0.6: odds * 1.4}, spread=0.01) if odds else None
    figure = lambda value: Thing(value=value, end=date(2026, 9, 30), start=None, form="10-Q", filed=date(2026, 10, 28))
    company = Thing(figures=dict(cash=figure(cash), debt_due=figure(due), debt_later=figure(500e6), cash_flow=figure(flow), capital_spending=figure(0)), cash=cash, debt_due=due, debt=due + 500e6, free_cash_flow=flow)
    return Thing(config=Thing(base=0.4, limits=Thing(oldest_days=90, recent_days=30)), used=method, book=Thing(best_bid=bid, best_ask=ask), market=Thing(question="Will it?"), entry=Thing(kind=kind, cutoff=date(2027, 12, 31)),
                 asof=date(2026, 12, 26), contract=None, warnings=[], company=company, events=events, missing=[])


def found(**changes):
    return {f.id: f for f in facts.facts_of(result(**changes))}


@pytest.mark.parametrize("bid, ask, side", [(0.10, 0.108, "no"), (0.001, 0.01, "yes"), (0.01, 0.02, None), (None, 0.02, None), (None, None, None)])
def test_which_way_the_gap_points(bid, ask, side):
    assert found(bid=bid, ask=ask)["price_against_credit"].points_to == side


@pytest.mark.parametrize("cash, side", [(100e6, "no"), (20e6, "yes")])
def test_cash_against_debt_due(cash, side):
    assert found(cash=cash)["cash_against_debt_due"].points_to == side


def test_a_secured_bond_means_the_odds_are_too_low():
    assert found(flags=("SECURED_BOND",))["credit_flag_1"].points_to == "yes"


@pytest.mark.parametrize("kind, side", [("filing", "no"), ("broad default", "yes")])
def test_the_kind_of_contract(kind, side):
    assert found(kind=kind)["contract_kind"].points_to == side


def test_text_facts_hold_no_numbers_to_copy():
    for f in found(flags=("TENOR_MISMATCH", "FEW_TRADES", "STALE", "SIGN_UNSETTLED", "SECURED_BOND"), events=()).values():
        assert f.number or number_in(f.value) is None, f
        assert number_in(f.label) is None or f.number, f


def test_without_credit_evidence_it_says_so():
    assert "credit_evidence" in found(odds=None) and "credit_odds" not in found(odds=None)


def test_when_the_base_recovery_is_impossible_the_lowest_odds_are_given():
    r = result()
    r.used.odds, r.estimate = {0.2: None, 0.4: None, 0.6: None}, Thing(floor=0.21, max_recovery=0.11)
    given = {f.id: f for f in facts.facts_of(r)}
    assert "credit_odds" not in given and given["credit_floor"].value == "21.00%" and given["credit_floor"].number
    assert given["price_against_credit"].points_to == "yes" and "lowest" in given["price_against_credit"].value
