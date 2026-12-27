"""What code checks in text from Claude: quotes against the document they come from, dates inside quotes, and numbers that should not be there."""
import re
from datetime import date, timedelta
from typing import Annotated

from pydantic import BeforeValidator

from ..terms import MONTHS

_PLAIN = str.maketrans({"“": '"', "”": '"', "„": '"', "‘": "'", "’": "'", "\u00a0": " "})
_NUMBER = re.compile(r"\d(?:[\d.,]*\d)?|\b(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|(?:thir|four|fif|six|seven|eigh|nine)teen|(?:twen|thir|for|fif|six|seven|eigh|nine)ty|"
                     r"dozens?|hundreds?|thousands?|millions?|billions?|trillions?|percent|double[ds]?|doubling|triple[ds]?|tripling|twice|half|halve[ds]?)\b", re.I)


def _unwrap(quote):
    """Without quotation marks put around the whole of it."""
    marks = "\"'“”„‘’"
    inside = quote.strip()[1:-1] if isinstance(quote, str) else ""
    return inside if inside and quote.strip()[0] in marks and quote.strip()[-1] in marks and not set(inside) & set(marks) else quote


Quote = Annotated[str, BeforeValidator(_unwrap)]


def _words(text):
    return " ".join(text.translate(_PLAIN).replace("'", '"').split())


def find_quote(quote, text):
    """Is it in the text, word for word? Only the style of quotation marks and the spacing may differ."""
    return bool(quote.strip()) and _words(quote) in _words(text)


_NAMES = re.compile(r"\bchapter (?:7|11|15)\b|\b(?:8-K|10-K|10-Q)s?\b", re.I)


def number_in(text):
    """The first number written in it, in digits or words, or None. 'One' is allowed: it is mostly not a count. So are the names of forms and chapters."""
    found = _NUMBER.search(_NAMES.sub("", text))
    return found and found[0]


def _month(name):
    return MONTHS.split("|").index(name) + 1


def _dates(quote, end):
    """Every date written in full, in order; None for one that does not exist, such as February 30."""
    found = []
    for m in re.finditer(rf"\b({MONTHS}) (\d{{1,2}})(?:,? (\d{{4}}))?\b", quote.translate(_PLAIN)):
        try:
            found.append(date(int(m[3] or end.year), _month(m[1]), int(m[2])))
        except ValueError:
            found.append(None)
    return found


def latest_date(quote, end):
    """The latest date in a passage about extra time, which often names the deadline too."""
    return max((d for d in _dates(quote, end) if d), default=None) or read_date(quote, end)


def read_date(quote, end):
    """The last date written in the quote. A date without a year takes that of `end`."""
    if found := _dates(quote, end):
        return found[-1]
    if m := re.search(r"\bbefore (\d{4})\b", quote):
        return date(int(m[1]) - 1, 12, 31)
    if m := re.search(rf"\bbefore ({MONTHS})\b", quote):
        return date(end.year, _month(m[1]), 1) - timedelta(1)
    if m := re.search(r"\bin (\d{4})\b", quote):
        return date(int(m[1]), 12, 31)
    return None
