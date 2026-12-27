"""Which company a market is about: from the words in its rules, checked against the SEC's list. Never decides a doubtful case."""
import json
import re
from dataclasses import dataclass

from . import names
from .sources.edgar import SUBMISSIONS
from .types import Company

TICKERS = "https://www.sec.gov/files/company_tickers.json"
STATES = set("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY PR GU VI".split())
_QUESTION = re.compile(r"^(?:will\s+)?(.+?)\s+(?:announces?|files?|declares?|defaults?|go(?:es)?|is|becomes?|insolvent)\b", re.I)
_LEGAL = r"(?P<legal>[^\n]{2,90}?)(?= \(|, (?:or|and|its|the|any|which|a)\b|\n|$)(?: \((?P<listed>[^)]*)\))?"
_DEFINITIONS = (re.compile(r'["“](?P<short>[^"”\n]{1,60})["”](?: \(or ["“][^"”\n]+["”]\))?(?: refers to |\s*: )' + _LEGAL), re.compile(r"^(?P<short>[^\n]{1,60}?) refers to " + _LEGAL, re.M))
_EXCHANGE = re.compile(r"([A-Z][\w ]*?):\s*([A-Z][A-Z0-9.\-]*)")
_US_EXCHANGE = re.compile(r"NYSE|Nasdaq|Cboe", re.I)


@dataclass(frozen=True)
class Named:
    """What the market's own words say. `legal` is None when the rules do not define the company."""
    short: str | None
    legal: str | None = None
    tickers: tuple[str, ...] = ()       # on US exchanges
    abroad: bool = False                # listed, but on no US exchange
    several: bool = False               # the rules list companies, and any one of them counts


@dataclass(frozen=True)
class Match:
    company: Company
    how: str
    doubts: tuple[str, ...]             # reasons a person has to decide; empty when there are none


def named(question, rules):
    found = _QUESTION.match(question.strip())
    if not found:
        return Named(None)
    asked = names.words(found[1])
    for pattern in _DEFINITIONS:
        for d in pattern.finditer(rules):
            defined = names.words(d["short"])
            if not defined or defined != asked[:len(defined)] and asked != defined[:len(asked)]:
                continue
            listed = _EXCHANGE.findall(d["listed"] or "")
            tickers = tuple(ticker for exchange, ticker in listed if _US_EXCHANGE.search(exchange))
            return Named(found[1], d["legal"].strip(), tickers, bool(listed) and not tickers)
    return Named(found[1], several=bool(re.search(r"any of the following[^.:]*:[^.]+,[^.]+\bor\b", rules)))


def _in_us(legal, abroad, record):
    """True, False, or None when the SEC's record and the name do not settle it."""
    if record:
        inc, business = record.get("stateOfIncorporation"), ((record.get("addresses") or {}).get("business") or {}).get("stateOrCountry")
        if inc:
            return True if inc in STATES else None if business in STATES else False
        if business:
            return business in STATES
    return False if abroad or names.form(legal) in names.FOREIGN else None


def _company(key, legal, cik, title, abroad, get):
    record = json.loads(get(f"submissions_{cik}.json", SUBMISSIONS.format(cik))) if cik else {}
    known = [n for n in (legal, title, *(f["name"] for f in record.get("formerNames") or [])) if n]
    return Company(key=re.sub(r"[^a-z0-9]+", "-", key.lower()).strip("-"), name=names.display(legal), cik=cik, us=_in_us(legal, abroad, record),
                   names=tuple({names.short(n): n for n in reversed(known)}.values())[::-1])


def listed(get):
    """Every company in the SEC's list of tickers."""
    return list(json.loads(get("company_tickers.json", TICKERS)).values())


def _unsure_of_country(company):
    return () if company.us is not None else (f"nothing says whether {company.name} is a US company",)


def match(name, get):
    """`get(name, url)` returns a page from the SEC."""
    rows, doubts = listed(get), []
    wanted = name.legal or name.short
    titles = {r["cik_str"]: r["title"] for r in rows}
    by_ticker = {r["cik_str"] for r in rows if r["ticker"] in name.tickers}
    if name.legal:
        same = {cik for cik, title in titles.items() if names.exact(title) == names.exact(name.legal)}
    else:
        doubts.append("the rules do not say which legal company this is")
        same = {cik for cik, title in titles.items() if names.strict(title) == names.strict(wanted)}
    found = sorted(by_ticker or same)
    cik = found[0] if len(found) == 1 else None
    if len(found) > 1:
        how = f"{wanted} fits {len(found)} companies in the SEC's list"
        doubts.append(f"{how}: " + ", ".join(f"{titles[c]} (CIK {c})" for c in found[:5]))
    elif cik is None:
        how = f"{wanted} is not in the SEC's list of companies with a ticker"
        doubts.append(f"{how}, so it is probably private, foreign or no longer listed")
    else:
        how = f"{'ticker ' + '/'.join(name.tickers) + ' in the rules' if by_ticker else 'its full name'} is {titles[cik]} (CIK {cik}) in the SEC's list"
        if by_ticker and names.strict(titles[cik]) != names.strict(wanted):
            doubts.append(f"the rules say {wanted}, but {how}")
    company = _company(name.short, wanted, cik, titles.get(cik), name.abroad, get)
    return Match(company, how, tuple(doubts) + _unsure_of_country(company))


def chosen(name, cik, get):
    """The company Claude picked from the SEC's list. Always a doubt, so a person has to agree."""
    title = next(r["title"] for r in listed(get) if r["cik_str"] == cik)
    company = _company(name.short, name.legal or title, cik, title, name.abroad, get)
    how = f"Claude picked {title} (CIK {cik}) from the SEC's list for {name.legal or name.short}"
    return Match(company, how, (how,) + _unsure_of_country(company))


def look_up(typed, get):
    """The company for a ticker or CIK a person typed, or None."""
    typed = typed.strip().upper()
    number = re.fullmatch(r"(?:CIK)?0*(\d+)", typed)
    row = next((r for r in listed(get) if (r["cik_str"] == int(number[1]) if number else r["ticker"] == typed)), None)
    if row is None:
        return None
    company = _company(names.display(row["title"]), row["title"], row["cik_str"], None, False, get)
    return Match(company, f"you typed {typed}, which is {row['title']} (CIK {row['cik_str']}) in the SEC's list", _unsure_of_country(company))
