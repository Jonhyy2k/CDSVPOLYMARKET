"""Contract terms by keyword, for running without an LLM. The rules are data: nothing in them is ever followed."""
import re
from dataclasses import dataclass
from datetime import date, datetime

_MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
_DAY = rf"((?:{_MONTHS}) \d{{1,2}}, \d{{4}})"
_FLAGS = {
    "ANNOUNCEMENT_COUNTS": r"An announcement will suffice",
    "CAN_BE_EXTENDED": r"extension period",
    "SUBSIDIARIES_COUNT": r"any Group Company",
    "MISSED_PAYMENT_COUNTS": r"Missed payment:",
    "DEBT_SWAP_COUNTS": r"Distressed restructuring:",
}


@dataclass(frozen=True)
class Terms:
    kind: str | None                        # "filing", "broad default", or None when this is not a credit market
    cutoff: date | None                     # as written in the question or rules
    flags: tuple[tuple[str, str], ...]      # (flag, the words in the rules it rests on)


def _date(text):
    return datetime.strptime(text, "%B %d, %Y").date()


def _cutoff(question, rules):
    if found := re.search(rf"\bby {_DAY}", question):
        return _date(found[1])
    if found := re.search(rf"(?:on or before|and|by) {_DAY}, 11:59 PM ET", rules):
        return _date(found[1])
    if found := re.search(r"\bbefore (\d{4})\b", question):
        return date(int(found[1]) - 1, 12, 31)
    return None


def _kind(question, rules):
    if re.search(r"\bdefaults?\b", question, re.I) and re.search(r"Credit Event", rules):
        return "broad default"
    if re.search(r"bankrupt|chapter (7|11)\b", question, re.I) or re.search(r"insolven", question, re.I) and re.search(r"bankrupt|chapter (7|11)\b", rules, re.I):
        return "filing"
    return None


def read_terms(question, rules):
    flags = tuple((flag, found[0]) for flag, pattern in _FLAGS.items() if (found := re.search(pattern, rules)))
    return Terms(_kind(question, rules), _cutoff(question, rules), flags)
