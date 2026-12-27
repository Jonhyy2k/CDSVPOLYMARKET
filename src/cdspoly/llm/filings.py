"""Stage 6: what recent 8-Ks say about the company's debts. Code cuts out the part to read and checks every quote and date."""
import html
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date

from pydantic import BaseModel

from ..http import SourceUnavailable
from ..sources.edgar import Filing
from ..store import NotSaved
from .checks import Quote, find_quote, number_in, read_date
from .client import Answer, Unavailable, choice

MOST = 5                                    # filings read in one report, latest first
LONGEST = 24_000                            # characters of one filing
_HIDDEN = re.compile(r"<ix:header\b.*?</ix:header>|<(head|style|script)\b.*?</\1>|<!--.*?-->", re.S | re.I)
_BLOCK = re.compile(r"</?(?:p|div|tr|br|table|li|ul|ol|h[1-6]|hr)\b[^>]*>", re.I)


class FilingFact(BaseModel):
    event: choice("bankruptcy", "missed payment or default", "debt demanded early", "waiver or changed debt terms", "debt exchange", "new debt", "debt repaid", "agreement ended",
                  "shares or convertibles sold", "merger or sale", "delisting notice", "other")
    summary: str
    date: Quote
    quote: Quote


class Facts(BaseModel):
    facts: list[FilingFact]


@dataclass(frozen=True)
class Event:
    filing: Filing
    fact: FilingFact
    day: date | None                        # read by code from the quoted date
    answer: Answer


TASK = """You read part of a company's 8-K, a report it must file with the SEC when something important happens. Report the facts that matter to whether the company can pay its debts: at most three, the most important first. An empty list is a good answer when nothing in it does. Report only what the text says.

Fields of each fact:
- event: the kind of event.
- summary: one plain sentence of at most 25 words for a reader who knows no jargon. It may not hold any number, amount, year or date, in digits or in words, not even in a name: write "some older notes", not "the 2028 notes", and "several lenders", not "two lenders". The quote carries the numbers.
- date: when it happened, as a passage copied from the text exactly that holds the whole date, such as "On December 14, 2026". Leave it empty if the text does not say. Do not use the date something falls due or matures.
- quote: the passage that shows the fact, copied from the text exactly, character for character, at most 45 words, without "..." and without joining separate passages. Include the amount if there is one."""


def extract(page):
    """The numbered items of an 8-K as lines of text, without the cover page and the list of exhibits. None if there are none."""
    text = _BLOCK.sub("\n", _HIDDEN.sub(" ", page.decode("utf-8", "replace")))
    text = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"</?t[dh]\b[^>]*>", " ", text)))
    lines = [line for raw in text.replace("\u200b", "").split("\n") if (line := " ".join(raw.split()))]
    start = next((n for n, line in enumerate(lines) if re.match(r"item\s*\d\.\d\d", line, re.I)), None)
    if start is None:
        return None
    end = next((n for n, line in enumerate(lines) if n > start and re.match(r"item\s*9\.01", line, re.I)), len(lines))
    kept = "\n".join(lines[start:end])
    return kept if len(kept) <= LONGEST else kept[:kept.rindex("\n", 0, LONGEST)] + "\n[The filing continues.]"


def _problems(f, text, filed):
    if not f.summary.strip():
        yield "a summary is empty"
    if number := number_in(f.summary):
        yield f'the summary "{f.summary}" holds a number, "{number}". Say it without that, also in names'
    if not find_quote(f.quote, text):
        yield f'this quote is not in the filing word for word: "{f.quote}"'
    if f.date and not find_quote(f.date, text):
        yield f'this date is not in the filing word for word: "{f.date}"'
    elif f.date and (day := read_date(f.date, filed)) is None:
        yield f'there is no date in "{f.date}"'
    elif f.date and day > filed:
        yield f'"{f.date}" is after the day the filing was made, so it is not when this happened. Leave it empty if the text does not say'


def check(found, text, filed):
    problems = ["there are more than three facts"] * (len(found.facts) > 3) + [p for f in found.facts for p in _problems(f, text, filed)]
    return "; ".join(problems) or None


def read(claude, filings, get):
    """(events, sentences on what is missing). `get(filing)` returns its page."""
    named = lambda f: f"8-K of {f.filed.day} {f.filed:%b %Y}"
    pages = []
    for f in filings[:MOST]:
        try:
            pages.append((f, get(f), None))
        except (SourceUnavailable, NotSaved) as problem:
            pages.append((f, None, str(problem)))

    def one(pair):
        filing, page, trouble = pair
        if trouble:
            return [], [f"{named(filing)}: {trouble}"]
        text = page and extract(page)
        if not text:
            return [], [f"{named(filing)}: no text to read"]
        try:
            answer = claude.ask("filing", TASK, text, Facts, lambda v: check(v, text, filing.filed), room=4000)
        except Unavailable as problem:
            return [], [f"{named(filing)}: not read, {problem}"]
        return [Event(filing, f, read_date(f.date, filing.filed) if f.date else None, answer) for f in answer.value.facts], []

    with ThreadPoolExecutor(MOST) as pool:
        done = list(pool.map(one, pages))
    older = len(filings) - MOST
    return [e for events, _ in done for e in events], [m for _, missing in done for m in missing] + ([f"{older} older watched 8-Ks were not read"] if older > 0 else [])
