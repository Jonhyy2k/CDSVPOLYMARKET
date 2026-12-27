import pytest

from cdspoly.compare.verdict import contract_odds, judge

FILING, BROAD = (0.5, 0.7, 1.0), (1.0, 1.25, 1.5)
G = 1.048


def call(side="NO", cost=0.9045, odds=None, ratios=FILING, grade="B", settled=True, **more):
    return judge(side, cost, G, odds or {0.2: 0.0126, 0.4: 0.0168, 0.6: 0.0250}, ratios, base_recovery=0.4, grade=grade, sign_settled=settled, **more)


def test_robust_when_no_wins_at_every_recovery_level():
    assert call().label == "ROBUST"


def test_base_only_when_one_recovery_level_removes_the_edge():
    assert call(odds={0.2: 0.03, 0.4: 0.04, 0.6: 0.06}).label == "BASE ONLY"        # limit is 0.0521


def test_no_edge_when_the_base_case_loses():
    assert call(odds={0.2: 0.05, 0.4: 0.07, 0.6: 0.10}).label == "NO EDGE"


def test_broad_default_contracts_are_tested_at_one_and_a_half_times_the_cds_odds():
    odds = {0.2: 0.030, 0.4: 0.036, 0.6: 0.040}         # 0.040 passes alone, 0.060 does not
    assert call(odds=odds, ratios=FILING).label == "ROBUST"
    assert call(odds=odds, ratios=BROAD).label == "BASE ONLY"


def test_yes_is_tested_at_half_the_cds_odds_on_filing_contracts():
    odds = {0.2: 0.25, 0.4: 0.30, 0.6: 0.42}
    assert call("YES", 0.218, odds, FILING).label == "BASE ONLY"        # 0.125 / 0.218 loses money
    assert call("YES", 0.218, odds, BROAD).label == "ROBUST"


@pytest.mark.parametrize("pd, ratio, odds", [(0.8, 1.5, 1.0), (0.2, 1.5, 0.3), (0.2, 0.5, 0.1)])
def test_contract_odds_scale_the_cds_odds_and_stop_at_one(pd, ratio, odds):
    assert contract_odds(pd, ratio) == pytest.approx(odds)


@pytest.mark.parametrize("grade", ["C", "D", None])
def test_no_verdict_below_grade_b(grade):
    assert call(grade=grade).label == "NO VERDICT"


def test_no_verdict_when_the_payment_sign_is_not_settled():
    assert call(settled=False).label == "NO VERDICT"


def test_no_verdict_when_40_percent_recovery_is_impossible():
    result = call(odds={0.2: None, 0.4: None, 0.6: None})
    assert result.label == "NO VERDICT"
    assert "recovery" in result.reason


def test_an_impossible_60_percent_recovery_is_left_out_of_the_test():
    assert call(odds={0.2: 0.0126, 0.4: 0.0168, 0.6: None}).label == "ROBUST"


def test_no_verdict_when_there_is_nothing_to_buy():
    assert call(cost=None).label == "NO VERDICT"


def test_a_reward_is_added_to_what_a_share_pays():
    odds = {0.2: 0.0494, 0.4: 0.0653, 0.6: 0.0964}          # loses to a T-bill: the limit is 0.0521
    assert call(odds=odds).label == "NO EDGE"
    helped = call(odds=odds, reward=0.0454)
    assert helped.label == "ROBUST"
    assert "+3.56%" in helped.reason                        # (1 - 0.0653 + 0.0454) / 0.9045 - 1.048


def test_a_reward_too_small_for_every_recovery_level_is_base_only():
    assert call(odds={0.2: 0.0494, 0.4: 0.0653, 0.6: 0.12}, reward=0.0454).label == "BASE ONLY"


def test_a_reward_never_makes_a_verdict_out_of_weak_evidence():
    assert call(grade="C", reward=0.5).label == "NO VERDICT"
