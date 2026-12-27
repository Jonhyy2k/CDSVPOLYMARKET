"""Turns odds and costs into one of four labels. A label describes the numbers; it is not advice to trade."""
from dataclasses import dataclass

from .costs import excess


@dataclass(frozen=True)
class Verdict:
    label: str
    reason: str


def contract_odds(pd, ratio):
    """Odds the contract pays YES, given CDS default odds and how much wider or narrower the contract's event is."""
    return min(1.0, pd * ratio)


def judge(side, cost, growth, odds, ratios, base_recovery, grade, sign_settled, reward=0.0):
    """odds maps each recovery level to default odds, or to None where that recovery is impossible. `reward` is what a share earns while it is held, in dollars."""
    if grade is None:
        return Verdict("NO VERDICT", "there is no usable credit evidence")
    if grade not in ("A", "B"):
        return Verdict("NO VERDICT", f"credit evidence is grade {grade}; A or B is needed")
    if not sign_settled:
        return Verdict("NO VERDICT", "no trade shows who paid the upfront, so the spread could be either of two values")
    if odds.get(base_recovery) is None:
        return Verdict("NO VERDICT", f"the traded price is impossible at {base_recovery:.0%} recovery")
    if cost is None:
        return Verdict("NO VERDICT", f"nobody is offering {side}")

    def edge(pd, ratio):
        yes = contract_odds(pd, ratio)
        return excess((yes if side == "YES" else 1 - yes) + reward, cost, growth)

    harsh = min(ratios) if side == "YES" else max(ratios)
    base = edge(odds[base_recovery], 1.0)
    size = f"{base:+.2%} against a T-bill at {base_recovery:.0%} recovery"
    if base <= 0:
        return Verdict("NO EDGE", size)
    with_multiple = "" if harsh == 1 else f" with {harsh:g} times the default odds"
    possible = {r: pd for r, pd in odds.items() if pd is not None}
    failed = [r for r, pd in possible.items() if edge(pd, harsh) <= 0]
    if failed:
        return Verdict("BASE ONLY", f"{size}, but negative at {', '.join(f'{r:.0%}' for r in failed)} recovery{with_multiple}")
    return Verdict("ROBUST", f"{size}, and positive at every possible recovery level{with_multiple}")
