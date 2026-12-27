"""Stage 9: the case for and against, in words. Claude sees a list of facts and names them; code fills in every number."""
import json
import re
from dataclasses import dataclass

from pydantic import BaseModel

from .checks import number_in

MOST = 4
OTHER = {"for_yes": "no", "for_no": "yes", "yes": "no", "no": "yes"}
_SLOT = re.compile(r"\{\{\s*(\w+)\s*\}\}")


@dataclass(frozen=True)
class Fact:
    id: str
    label: str
    value: str                              # as the report shows it
    number: bool = False                    # it may be filled into a sentence
    points_to: str | None = None            # "yes" or "no", where code can tell


class Point(BaseModel):
    text: str
    facts: list[str]


class Narrative(BaseModel):
    for_yes: list[Point]
    for_no: list[Point]
    would_change: list[Point]


TASK = f"""A prediction market pays "Yes" if a company goes bankrupt or defaults by a set date. You get a list of facts about the market, the company's credit and its filings. Write the two sides of the argument for a reader who will decide for themselves. Use only the facts in the list, never outside knowledge.

- for_yes: the best reasons to think that it will pay "Yes", or that "Yes" is likelier than the Polymarket price says. One to {MOST} points.
- for_no: the best reasons to think that it will not. One to {MOST} points.
- would_change: what new information would change the view. One to three points. The facts under "missing" are a good place to look.

Each point has:
- text: one plain sentence of at most 30 words. Never write a number, amount, percentage or date yourself, in digits or in words. To show one, write its id in double brackets, such as {{{{cds_odds}}}}; code fills in the value. Only facts marked "number": true can be written that way. Mention the others in your own words.
- facts: the ids of the facts that the point rests on. Every point under for_yes and for_no needs at least one.

Some facts say which answer they point to; a point under the other answer may not rest on them alone. Do not compare or combine numbers yourself: there are facts that say how they compare. Say "over the last year", not a number of months. Do not say what to buy. A Polymarket price above what credit implies is a reason for "No", and a price below it is a reason for "Yes". Do not repeat a point on both sides. If one side is weak, say so in one point rather than inventing reasons."""


def _problems(side, p, facts, needs):
    known, used, rest = {f.id: f for f in facts}, slots(p.text), _SLOT.sub("", p.text)
    if not p.text.strip():
        yield "is empty"
    for i in dict.fromkeys(i for i in [*used, *p.facts] if i not in known):
        yield f"names a fact that is not in the list, {i}"
    for i in (i for i in used if i in known and not known[i].number):
        yield f"fills in {i}, which is not a number. Say it in words and name it under facts"
    if "{" in rest or "}" in rest:
        yield "has wrong brackets"
    if number := number_in(rest):
        yield f'holds a number you wrote yourself, "{number}"'
    if needs and not used and not p.facts:
        yield "rests on no fact"
    ways = {known[i].points_to for i in [*used, *p.facts] if i in known}
    if needs and OTHER[side] in ways and OTHER[OTHER[side]] not in ways:
        against = next(i for i in [*used, *p.facts] if i in known and known[i].points_to == OTHER[side])
        yield f"rests on {against}, which points to {OTHER[side]}, so it does not belong here"


def check(n, facts):
    problems = []
    for side, most, needs in (("for_yes", MOST, True), ("for_no", MOST, True), ("would_change", 3, False)):
        points = getattr(n, side)
        if not points:
            problems.append(f"{side} is empty")
        if len(points) > most:
            problems.append(f"{side} has {len(points)} points; at most {most}")
        problems += [f'{side}, "{p.text}": {found}' for p in points for found in _problems(side, p, facts, needs)]
    return "; ".join(problems) or None


def slots(text):
    """The ids written in brackets."""
    return _SLOT.findall(text)


def fill(text, facts):
    values = {f.id: f.value for f in facts}
    return _SLOT.sub(lambda m: values[m[1]], text)


def write(claude, facts):
    """An Answer holding a Narrative. Raises Unavailable."""
    text = json.dumps([{"id": f.id, "what": f.label, "value": f.value, "number": f.number, "points to": f.points_to} for f in facts], indent=1, ensure_ascii=False)
    return claude.ask("narrative", TASK, text, Narrative, lambda n: check(n, facts), effort="medium", room=6000)
