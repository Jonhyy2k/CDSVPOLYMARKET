"""Stage 3 with Claude, only when code finds no exact match: code picks the candidates, Claude picks one or none, and a person still confirms."""
import json
from collections import Counter

from pydantic import BaseModel

from .. import identify, names

MOST = 10
RULES = 1500                                # characters of the rules that are sent
_COMMON = {"THE", "AND", "OF", "FOR", "US", "USA", "GLOBAL", "INTERNATIONAL", "AMERICAN", "AMERICA", "NATIONAL", "GROUP", "HOLDINGS", "HOLDING", "TRUST", "FUND", "CAPITAL", "FINANCIAL",
           "BANCORP", "PARTNERS", "TECHNOLOGIES", "TECHNOLOGY", "ENERGY", "AIRLINES", "AIR", "DEFAULT"} | names.LEGAL


class Choice(BaseModel):
    id: str


TASK = f"""A prediction market is about one company. You get the question, the start of its rules, the names used for the company, and a list of companies from the SEC. Say which company in the list is that same company.

- id: the id of the company in the list, or "none".

Answer "none" unless you are sure it is the same company, or the listed parent that carries on the same business. A similar name is not enough: a company in another trade, a fund, a supplier or a former owner is "none". A wrong match is much worse than "none"."""


def candidates(wanted, listed):
    """At most ten companies from the SEC's list that share a telling word with these names, the rarest words first."""
    asked = {w for name in wanted for w in names.words(name)} - _COMMON
    titles = {r["cik_str"]: (r, set(names.words(r["title"]))) for r in reversed(listed)}
    seen = Counter(w for _, words in titles.values() for w in words & asked)
    score = lambda row, words: sum(1 / seen[w] for w in words & asked) + (row["ticker"] in asked)
    ranked = sorted(((score(row, words), -cik, row) for cik, (row, words) in titles.items() if words & asked or row["ticker"] in asked), key=lambda x: x[:2], reverse=True)
    return [row for *_, row in ranked[:MOST]]


def match(claude, question, rules, name, get):
    """A Match that a person has to confirm, or None. Raises Unavailable."""
    wanted = [n for n in (name.legal, name.short) if n]
    offered = candidates(wanted, identify.listed(get)) if wanted else []
    if not offered:
        return None
    ids = {str(c["cik_str"]) for c in offered}
    text = json.dumps({"question": question, "rules": rules[:RULES], "names": wanted, "companies": [{"id": str(c["cik_str"]), "name": c["title"], "ticker": c["ticker"]} for c in offered]}, indent=1, ensure_ascii=False)
    answer = claude.ask("entity", TASK, text, Choice, lambda v: None if v.id in ids | {"none"} else f'"{v.id}" is not an id in the list')
    return None if answer.value.id == "none" else identify.chosen(name, int(answer.value.id), get)
