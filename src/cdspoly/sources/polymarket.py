"""Polymarket's public market and order book pages. Read-only: nothing here logs in, signs or trades."""
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo

from ..http import SourceUnavailable
from ..types import Source

GAMMA, CLOB, DATA = "https://gamma-api.polymarket.com", "https://clob.polymarket.com", "https://data-api.polymarket.com/v2"
JSON = (b"[", b"{")
REWARDS_PAGE = "https://docs.polymarket.com/concepts/positions-tokens.md"
HIGHEST_REWARD = 0.20                   # a year. Above this the page was misread or has changed
EASTERN = ZoneInfo("America/New_York")


class MarketError(ValueError):
    """Something about the requested market stops the report. The message is meant to be read by a person."""


class BadReference(MarketError):
    pass


class MarketNotFound(MarketError):
    pass


class ChooseMarket(MarketError):
    def __init__(self, message, options):
        super().__init__(message)
        self.options = options              # (slug, question) of each open market


class UnsupportedMarket(MarketError):
    pass


@dataclass(frozen=True)
class Market:
    slug: str
    question: str
    condition_id: str
    rules: str
    api_end: date                           # US Eastern date
    closed: bool
    fee_rate: float
    yes_token: str
    no_token: str
    version: str
    volume: float | None
    source: Source | None = None
    holding_rewards: bool | None = None     # None: Polymarket does not say


@dataclass(frozen=True)
class Book:
    bids: list
    asks: list
    source: Source | None = None

    @property
    def best_bid(self):
        return max((price for price, _ in self.bids), default=None)

    @property
    def best_ask(self):
        return min((price for price, _ in self.asks), default=None)

    @property
    def middle(self):
        """Middle price of YES, or None if nobody is quoting one side."""
        return None if self.best_bid is None or self.best_ask is None else (self.best_bid + self.best_ask) / 2


def parse_reference(text):
    """('event' | 'market' | 'slug' | 'condition' | 'id' | 'token', value)"""
    text = text.strip()
    if re.fullmatch(r"\d+", text):          # Polymarket's own number for a market, or the far longer one for its YES or NO share
        return "token" if len(text) > 20 else "id", text
    if re.fullmatch(r"0x[0-9a-fA-F]{64}", text):
        return "condition", text
    if "/" in text:
        parts = urlsplit(text if "://" in text else "https://" + text)
        steps = [s for s in parts.path.split("/") if s]
        if (parts.hostname or "").removeprefix("www.") == "polymarket.com":
            if "event" in steps:
                after = steps[steps.index("event") + 1:]
                if len(after) == 1:
                    return "event", after[0]
                if len(after) == 2:
                    return "market", after[1]
            if "market" in steps and len(steps) > steps.index("market") + 1:
                return "market", steps[steps.index("market") + 1]
        raise BadReference(f"not a Polymarket market or event address: {text}")
    if not re.fullmatch(r"[A-Za-z0-9-]+", text):
        raise BadReference(f"not a market address, slug or ID: {text!r}")
    return "slug", text


_ID_QUERIES = {"condition": "condition_ids", "id": "id", "token": "clob_token_ids"}


def printable(text):
    """Without control characters, which could rewrite what a terminal shows."""
    return "".join(c for c in text if c.isprintable())


def _fee_rate(m):
    if not m.get("feesEnabled"):
        return 0.0
    schedule = m.get("feeSchedule") or {}
    if "rate" not in schedule or schedule.get("exponent") != 1:
        raise UnsupportedMarket(f"unknown fee formula for {m['slug']}: {m.get('feeSchedule')}")
    return float(schedule["rate"])


def read_reward_rate(page):
    """Yearly rate of the holding rewards in Polymarket's documentation, or None unless the section gives exactly one believable rate."""
    section = re.search(r"^#+ Holding Rewards\s*$(.*?)(?=^#|\Z)", page, re.M | re.S)
    rates = {float(r) / 100 for r in re.findall(r"(\d+(?:\.\d+)?)%\s+annualized", section[1])} if section else set()
    return rates.pop() if len(rates) == 1 and 0 < max(rates) <= HIGHEST_REWARD else None


def parse_market(m, source=None):
    tokens = dict(zip(json.loads(m["outcomes"]), json.loads(m["clobTokenIds"])))
    if set(tokens) != {"Yes", "No"}:
        raise UnsupportedMarket(f"{m['slug']} is not a Yes/No market")
    end = datetime.fromisoformat(m["endDate"].replace("Z", "+00:00")).astimezone(EASTERN).date()
    pays = m.get("holdingRewardsEnabled")
    return Market(slug=m["slug"], question=printable(m["question"]), condition_id=m["conditionId"], rules=m["description"], api_end=end, closed=bool(m["closed"]),
                  fee_rate=_fee_rate(m), yes_token=tokens["Yes"], no_token=tokens["No"], version=m.get("version") or "unknown",
                  volume=m.get("volumeNum"), source=source, holding_rewards=pays if isinstance(pays, bool) else None)


def parse_book(body, source=None):
    side = lambda name: [(float(level["price"]), float(level["size"])) for level in body.get(name) or []]
    return Book(bids=side("bids"), asks=side("asks"), source=source)


def find_market(get, text):
    """`get(url, name)` returns (body, source). Raises MarketError with a clear reason if there is no single market."""
    kind, value = parse_reference(text)

    def markets(query, name):
        for extra in ("", "&closed=true"):          # closed markets are only returned when asked for
            body, source = get(f"{GAMMA}/markets?{query}{extra}", name)
            if found := json.loads(body):
                return found, source
        return [], None

    if kind in ("market", "slug"):
        found, source = markets(f"slug={quote(value)}", f"market_{value}")
    elif kind in _ID_QUERIES:
        found, source = markets(f"{_ID_QUERIES[kind]}={value}", f"market_{value}")
    else:
        found, source = [], None
    if not found and kind in ("event", "slug"):
        body, source = get(f"{GAMMA}/events?slug={quote(value)}", f"event_{value}")
        page = json.loads(body)
        event = page[0] if isinstance(page, list) and page else page
        found = event.get("markets", []) if event else []
    if not found:
        raise MarketNotFound(f"Polymarket has no market for {text}")
    if len(found) > 1:
        options = tuple((m["slug"], printable(m["question"])) for m in found if not m.get("closed"))
        raise ChooseMarket(f"This event has {len(found)} markets. Run the report again with one of these:\n" + "\n".join(f"  {slug}" for slug, _ in options), options)
    return parse_market(found[0], source)


def book_url(token):
    return f"{CLOB}/book?token_id={token}"


def read_book(raw, market):
    """The YES book. NO needs no second request: buying NO means hitting YES bids."""
    body, source = raw.get("polymarket", f"book_{market.slug}", book_url(market.yes_token), starts=JSON)
    return parse_book(json.loads(body), source)


# ---------- history ----------
def _all_pages(raw, name, url):
    rows, cursor = [], None
    while True:
        page = json.loads(raw.get("polymarket", name, url + (f"&cursor={quote(cursor)}" if cursor else ""), starts=JSON)[0])
        rows += page["data"]
        if not page["pagination"]["has_more"]:
            return rows
        cursor = page["pagination"]["next_cursor"]
        if not cursor:
            raise SourceUnavailable(f"Polymarket says there is more history for {name} but not how to get it")


_when = lambda row: datetime.fromtimestamp(row["timestamp"], timezone.utc)


def price_history(raw, market):
    """(time, middle of bid and ask) for the whole life of the market, oldest first. A point holds the first price of its three hours.

    Points of zero width are left out: the price of this moment, and the payout once a market is settled.
    """
    rows = _all_pages(raw, f"prices_{market.slug}", f"{DATA}/prices-history?token_id={market.yes_token}&interval=max&bucket_seconds=10800")
    return sorted((_when(r), float(r["price"])) for r in rows if r["resolution_seconds"])


def trade_history(raw, market):
    """(time, price as odds of YES) of every trade, oldest first. A NO bought at 0.86 is a YES at 0.14."""
    as_yes = {market.yes_token: lambda p: p, market.no_token: lambda p: 1 - p}
    return sorted((_when(r), as_yes[r["token_id"]](float(r["price"]))) for r in _all_pages(raw, f"trades_{market.slug}", f"{DATA}/trades?condition={market.condition_id}&limit=1000"))
