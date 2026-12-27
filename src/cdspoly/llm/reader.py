"""Everything Claude does in one report, and why a part is missing when it is. Nothing here can stop a report."""
from dataclasses import dataclass

from . import contract, entity, filings, narrative
from .client import Answer, Unavailable

PARTS = {"contract": "the contract terms", "company": "a company to suggest", "filings": "facts from the 8-Ks", "case": "the case for and against"}


@dataclass(frozen=True)
class Case:
    """The two sides as the report shows them, with every number filled in. Each point is (sentence, labels of the facts behind it)."""
    for_yes: tuple
    for_no: tuple
    would_change: tuple
    answer: Answer


class Reader:
    def __init__(self, claude, market):
        self.claude, self.failed, self.gaps = claude, [], []
        if claude:
            claude.market = market.slug

    def _try(self, part, ask):
        if self.claude is None:
            return None
        try:
            return ask()
        except Unavailable as problem:
            self.failed.append((PARTS[part], str(problem)))
            return None

    def contract(self, market):
        """An Answer holding a Contract, or None."""
        return self._try("contract", lambda: contract.read(self.claude, market.question, market.rules, market.api_end))

    def company(self, market, named, get):
        """An identify.Match for a person to confirm, or None."""
        return self._try("company", lambda: entity.match(self.claude, market.question, market.rules, named, get))

    def filings(self, watched, get):
        """Events from the 8-Ks with a watched item, latest first."""
        if self.claude is None or not watched:
            return []
        if self.claude.stopped:                 # no use downloading what cannot be read
            self.failed.append((PARTS["filings"], self.claude.stopped))
            return []
        events, missing = filings.read(self.claude, watched, get)
        reasons = {m.split("not read, ", 1)[1] for m in missing if "not read, " in m}
        if len(reasons) == 1 and not events and len(missing) == len(watched[:filings.MOST]):      # the same trouble for all of them: said once
            self.failed.append((PARTS["filings"], reasons.pop()))
        else:
            self.gaps += missing
        return events

    def case(self, facts):
        answer = self._try("case", lambda: narrative.write(self.claude, facts))
        if answer is None:
            return None
        labels = {f.id: f.label for f in facts}
        side = lambda points: tuple((narrative.fill(p.text, facts), tuple(dict.fromkeys(labels[i] for i in [*p.facts, *narrative.slots(p.text)]))) for p in points)
        return Case(side(answer.value.for_yes), side(answer.value.for_no), side(answer.value.would_change), answer)

    @property
    def missing(self):
        """Sentences for the report. Parts missing for one reason share a sentence."""
        if self.claude is None:
            return ["Claude was not asked (--no-llm), so there are only keyword flags for the contract, no facts from the 8-Ks and no case for and against"]
        parts = {}
        for part, why in self.failed:
            parts.setdefault(why, []).append(part)
        listed = lambda p: p[0] if len(p) == 1 else ", ".join(p[:-1]) + " and " + p[-1]
        return [f"Claude did not give {listed(p)}: {why}" for why, p in parts.items()] + self.gaps
