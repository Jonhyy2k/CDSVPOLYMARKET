"""Compares Claude's reading of a contract with the labels in contracts.yaml."""
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import yaml

from cdspoly import names
from cdspoly.llm.checks import latest_date, read_date
from cdspoly.llm.contract import EVENTS
from cdspoly.sources.polymarket import EASTERN

HERE = Path(__file__).parent


@dataclass(frozen=True)
class Field:
    name: str
    wanted: tuple
    got: object
    right: bool


def load():
    cases = yaml.safe_load((HERE / "contracts.yaml").read_text(encoding="utf-8"))
    return [c | {"rules": (HERE / "rules" / f"{c['slug']}.txt").read_text(encoding="utf-8")} for c in cases]


def load_names():
    return yaml.safe_load((HERE / "names.yaml").read_text(encoding="utf-8"))


def accepted(label):
    return tuple(label) if isinstance(label, list) else (label,)


def api_end(case):
    return datetime.fromisoformat(case["api_end"].replace("Z", "+00:00")).astimezone(EASTERN).date()


def grade(case, answer):
    """One Field for each label. Without an answer every one is wrong. A market about something else has only its kind to get right."""
    field = lambda name, wanted, got: Field(name, accepted(wanted), got, got in accepted(wanted))
    fields = [field("kind", case["kind"], answer and answer.kind)]
    if "events" not in case:
        return fields
    day = lambda quote: str(read_date(quote, api_end(case)))
    company = Field("company", accepted(case["company"]), answer and answer.company, bool(answer) and names.exact(answer.company) in {names.exact(n) for n in case["company"]})
    fields += [company, field("deadline", case["deadline"], answer and day(answer.deadline)), field("later", case["later"], answer and (str(latest_date(answer.later.quote, api_end(case))) if answer.later.answer == "yes" else "none"))]
    return fields + [field(name, case["events"][name], answer and getattr(answer.events, name).answer) for name in EVENTS]
