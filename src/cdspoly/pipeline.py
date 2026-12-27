"""Runs the stages in order: market, contract, credit, model, compare."""
from dataclasses import dataclass, replace

from . import identify, names
from .compare import costs, depth
from .compare.verdict import Verdict, contract_odds, judge
from .facts import facts_of
from .llm.checks import latest_date, read_date
from .llm.client import Settings
from .llm.reader import Reader
from .manual import Manual
from .model import fallback
from .model.fallback import Method
from .model.grade import Estimate, Limits, estimate, select
from .registry import Entry
from .settings import read_yaml
from .http import SourceUnavailable
from .sources import dtcc, edgar, polymarket, rates
from .sources.polymarket import EASTERN, Book, Market, MarketError
from .store import NotSaved
from .terms import Terms, read_terms


class Refused(MarketError):
    pass


class Finished(Refused):
    """The market is closed or past its cut-off."""


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    base: float
    recoveries: tuple
    ratios: dict                    # contract kind -> odds of YES as multiples of the CDS odds
    limits: Limits
    sizes: tuple
    round_trip: float
    default_rates: dict             # rating bucket -> odds within (1 year, 2 years)
    default_rates_source: str
    indices: dict                   # rating bucket -> FRED series
    llm: Settings


@dataclass(frozen=True)
class Rewards:
    """Polymarket's holding rewards in this market."""
    pays: bool | None               # None: Polymarket does not say
    rate: float | None = None       # a year, on the value of the position
    source: object = None
    problem: str = ""               # why they cannot be counted


@dataclass(frozen=True)
class WithRewards:
    """One side again, with the holding rewards counted."""
    verdict: Verdict
    excess: float | None            # return over a T-bill at the base odds
    capacity: float | None


@dataclass(frozen=True)
class Side:
    name: str                       # "YES" or "NO"
    cost: float | None              # best price including the fee
    limit: float | None             # odds of YES at which this side only matches a T-bill
    fills: dict                     # dollars -> Fill
    round_trip: depth.RoundTrip
    capacity: float | None          # dollars that beat a T-bill at the base odds
    excess: dict                    # (recovery, ratio) -> return over a T-bill
    verdict: Verdict                # without holding rewards
    reward: float | None            # dollars a share earns in holding rewards by the cut-off. None: not known
    with_rewards: WithRewards | None        # None: the market pays none, or they cannot be counted


@dataclass(frozen=True)
class Result:
    config: Config
    entry: Entry
    market: Market
    terms: Terms
    book: Book
    asof: object
    years: float
    tbill: float
    tbill_day: object
    tbill_source: object
    growth: float
    trades: list
    dtcc_sources: list
    dtcc_missing: list
    dtcc_names: tuple               # what DTCC calls the company
    estimate: Estimate              # from CDS trades
    methods: list                   # every method available, best first
    company: object                 # edgar.Accounts, or None
    index_source: object            # where the rating index came from, if one was used
    rewards: Rewards
    sides: tuple
    warnings: list                  # (flag, sentence)
    missing: list                   # sentences
    contract: object = None         # an Answer holding Claude's reading of the rules, or None
    events: tuple = ()              # facts Claude found in recent 8-Ks
    case: object = None             # the case for and against, or None

    @property
    def used(self):
        return self.methods[0] if self.methods else None

    @property
    def ratios(self):
        return self.config.ratios[self.entry.kind]


def load_config(path):
    c = read_yaml(path, ConfigError)
    base, levels = c["recovery"]["base"], tuple(c["recovery"]["levels"])
    if base not in levels:
        raise ConfigError(f"config.yaml: base recovery {base} must be one of the levels {levels}")
    return Config(base=base, recoveries=levels, ratios={k: tuple(v) for k, v in c["filing_share"].items()}, limits=Limits(**c["trades"]),
                  sizes=tuple(c["orders"]["sizes"]), round_trip=c["orders"]["round_trip"],
                  default_rates={k: tuple(v) for k, v in c["ratings"]["default_rates"].items()}, default_rates_source=c["ratings"]["source"],
                  indices=c["ratings"]["indices"],
                  llm=Settings(c["llm"]["model"], c["llm"]["fallback"], c["llm"]["cap"], c["llm"]["longest"], {model: tuple(p) for model, p in c["llm"]["prices"].items()}))


@dataclass(frozen=True)
class Proposal:
    """What a market seems to be about, before anyone has agreed."""
    entry: Entry
    listed: bool                    # it is in registry.yaml
    how: str = ""                   # how the company was found
    doubts: tuple = ()              # reasons a person has to decide


def sec_page(raw):
    return lambda name, url: raw.get("sec", name, url, starts=b"{")[0]


def known_company(company, registry):
    """The registry's own entry for this company, which may hold more than a match can find."""
    same = lambda c: c.cik == company.cik if company.cik else c.cik is None and {names.exact(n) for n in c.names} & {names.exact(n) for n in company.names}
    return next((e.company for e in registry.values() if same(e.company)), None)


def with_company(entry, company, registry):
    """`entry` about `company`, under a key no other company uses."""
    if known := known_company(company, registry):
        return replace(entry, company=known)
    taken = {e.company.key for e in registry.values()}
    return replace(entry, company=replace(company, key=f"{company.key}-{company.cik or len(taken)}") if company.key in taken else company)


def _kind_doubts(terms, contract):
    """Reasons a person has to decide whether this is a credit market, and of which kind."""
    if contract is None or contract.value.kind == terms.kind:
        return ()
    if terms.kind is None:
        return (f"only Claude reads this as a market about a company's {'bankruptcy' if contract.value.kind == 'filing' else 'default'}; the usual words are not in it",)
    if contract.value.kind == "neither":
        return ("Claude reads this market as not being about a company's bankruptcy or default",)
    return (f"the words in the rules point to a {terms.kind} contract, and Claude reads it as {contract.value.kind}",)


def _quoted_cutoff(market, contract):
    return read_date(contract.value.deadline, market.api_end) if contract and contract.value.kind != "neither" else None


def _propose(market, terms, registry, raw, contract, reader):
    if listed := registry.get(market.slug):
        return Proposal(listed, True)
    named = identify.named(market.question, market.rules)
    if named.several:
        raise Refused(f"Refused: this market covers several companies, and a report compares one.\n  {market.question}")
    match = identify.match(named, sec_page(raw))
    if match.company.cik is None and named.short:
        match = reader.company(market, named, sec_page(raw)) or match
    read = _quoted_cutoff(market, contract)
    entry = with_company(Entry(match.company, terms.kind or contract.value.kind, terms.cutoff or read or market.api_end, False), match.company, registry)
    picked = reader.claude is not None and match.how.startswith("Claude")
    doubts = () if entry.company is not match.company and entry.company.us and not picked else match.doubts
    if read and terms.cutoff and read != terms.cutoff:
        doubts += (f"the cut-off reads as {terms.cutoff:%d %b %Y} by keyword and as {read:%d %b %Y} in the words Claude quotes",)
    return Proposal(entry, False, match.how, doubts + _kind_doubts(terms, contract))


def automatic(market, proposal, found_as):
    """With nobody to ask: the registry's entry, or a match that leaves no doubt."""
    if proposal.listed or not proposal.doubts:
        return proposal.entry
    raise Refused("Refused: it is not certain what this market is about.\n" + "".join(f"  - {d}\n" for d in proposal.doubts)
                  + "Run `python run.py` with this market and confirm it once.")


def _check_market(market, terms, contract):
    if terms.kind is None and (contract is None or contract.value.kind == "neither"):
        raise Refused(f"Refused: this market is not about a company's bankruptcy or default.\n  {market.question}")
    if market.closed:
        raise Finished(f"Refused: this market is closed.\n  {market.question}")


def check_entry(entry, asof):
    if entry.company.us is False:
        raise Refused(f"Refused: {entry.company.name} is not a US company. Version 1 covers US issuers only.")
    if entry.cutoff <= asof:
        raise Finished(f"Refused: the cut-off was {entry.cutoff:%d %b %Y}, so there is no time left to price.")


def _warnings(market, terms, entry, proposal, contract):
    found = []
    if not entry.confirmed:
        found.append(("NOT_CONFIRMED", "you have not yet confirmed this market's company, kind and cut-off in registry.yaml" if proposal.listed
                      else f"the company was matched automatically: {proposal.how}. Run run.py with this market to confirm it once"))
    if terms.kind and terms.kind != entry.kind:
        found.append(("KIND_DIFFERS_FROM_RULES", f"registry says {entry.kind}, the rules read as {terms.kind}"))
    if contract and contract.value.kind != entry.kind:
        found.append(("KIND_DIFFERS_FROM_RULES", f"the report uses {entry.kind}, and Claude reads the rules as {'something else' if contract.value.kind == 'neither' else contract.value.kind}"))
    read = _quoted_cutoff(market, contract)
    if terms.cutoff is None and read is None:
        found.append(("CUTOFF_NOT_FOUND_IN_RULES", f"using {entry.cutoff:%d %b %Y}, " + ("from the registry" if proposal.listed else "Polymarket's end date")))
    for cutoff in dict.fromkeys(c for c in (terms.cutoff, read) if c and c != entry.cutoff):
        found.append(("CUTOFF_DIFFERS_FROM_RULES", f"the report uses {entry.cutoff:%d %b %Y}, the rules say {cutoff:%d %b %Y}"))
    if contract and contract.value.later.answer == "yes" and (later := latest_date(contract.value.later.quote, market.api_end)) and later > entry.cutoff:
        found.append(("LATER_EVENTS_CAN_COUNT", f"some events up to {later:%d %b %Y} can still count, and the odds here stop at the cut-off: “{contract.value.later.quote}”"))
    if market.api_end != entry.cutoff:
        found.append(("API_END_DATE_DIFFERS", f"Polymarket's end date is {market.api_end:%d %b %Y}; the report uses {entry.cutoff:%d %b %Y}"))
    return found


def _fallbacks(manual, raw, asof, years, config):
    """Methods other than CDS trades, the source of the index, and what could not be had."""
    methods, missing, index_source = [], [], None
    levels, oldest = config.recoveries, config.limits.oldest_days
    if manual.bond is None:
        missing.append("Own bond spread: none in manual_inputs.yaml")
    elif method := fallback.bond_method(manual.bond, asof, years, levels, oldest):
        methods.append(method)
    else:
        missing.append(f"Own bond spread: the one in manual_inputs.yaml is from {manual.bond.date:%d %b %Y}, {oldest} days old or more")
    if manual.rating is None:
        missing.append("Rating history and index: no rating in manual_inputs.yaml")
        return methods, missing, index_source
    series = config.indices[manual.rating.bucket]
    body, index_source = raw.get("fred", f"{series}.csv", rates.URL.format(series), starts=b"observation_date")
    methods.append(fallback.index_method(manual.rating, *rates.latest_yield(body, asof), years, levels))
    if method := fallback.rating_method(manual.rating, config.default_rates, years, levels):
        methods.append(method)
    else:
        missing.append(f"Rating history: the table has no figure for {manual.rating.bucket} over {years:.1f} years")
    return methods, missing, index_source


def _rewards(market, book, raw):
    if not market.holding_rewards:
        return Rewards(market.holding_rewards, problem="Polymarket's data does not say whether this market pays them" if market.holding_rewards is None else "")
    try:
        body, source = raw.get("polymarket", "holding_rewards.md", polymarket.REWARDS_PAGE, keep_failure=True)
    except (SourceUnavailable, NotSaved) as problem:
        return Rewards(True, problem=f"this market pays them, but the rate could not be read: {problem}")
    rate = polymarket.read_reward_rate(body.decode("utf-8", "replace"))
    problem = (f"this market pays them, but there is no single rate on {polymarket.REWARDS_PAGE}" if rate is None
               else "this market pays them on the middle price, and there is no middle price without both a bid and an ask" if book.middle is None else "")
    return Rewards(True, rate, source, problem)


def _side(name, book, fee, growth, method, ratios, config, rewards, years):
    buy_from, sell_to = (depth.opposite(book.bids), depth.opposite(book.asks)) if name == "NO" else (book.asks, book.bids)
    best = min((price for price, _ in buy_from), default=None)
    cost = None if best is None else costs.share_cost(best, fee)
    wins = lambda pd, ratio: contract_odds(pd, ratio) if name == "YES" else 1 - contract_odds(pd, ratio)
    odds = method.odds if method else {}
    base = odds.get(config.base)
    capacity = lambda reward: None if base is None else depth.capacity(buy_from, wins(base, 1.0) + reward, growth, fee)
    verdict = lambda reward: judge(name, cost, growth, odds, ratios, config.base, method and method.grade, method is None or method.settled, reward)
    reward = with_rewards = None
    if not rewards.problem:
        reward = costs.holding_reward(rewards.rate, years, book.middle if name == "YES" else 1 - book.middle) if rewards.pays else 0.0
    if reward:
        with_rewards = WithRewards(verdict(reward), None if base is None or cost is None else costs.excess(wins(base, 1.0) + reward, cost, growth), capacity(reward))
    return Side(
        name=name, cost=cost,
        limit=None if cost is None else costs.max_yes_odds(cost, growth) if name == "NO" else cost * growth,
        fills={usd: depth.buy(buy_from, usd, fee) for usd in config.sizes},
        round_trip=depth.round_trip(buy_from, sell_to, config.round_trip, fee),
        capacity=capacity(0.0),
        excess={(r, ratio): costs.excess(wins(pd, ratio), cost, growth) for r, pd in odds.items() if pd is not None and cost for ratio in ratios},
        verdict=verdict(0.0), reward=reward, with_rewards=with_rewards)


def read_reports(raw, asof, days):
    """Everything DTCC published in the window, for all companies."""
    rows, sources, missing = dtcc.load(raw, asof, days)
    reports = dtcc.latest_versions(rows)
    return reports, dtcc.shared_payments(reports), sources, missing


def run(reference, config, registry, raw, manual={}, decide=automatic, read_reports=read_reports, with_filings=True, claude=None):
    """`decide(market, proposal, found_as)` returns the entry to use, or raises Refused. `found_as(company)` gives the names DTCC uses for it.
    The daily log passes a `read_reports` that remembers, and leaves out Claude and the company's filings, which stay available at the SEC."""
    market = polymarket.find_market(lambda url, name: raw.get("polymarket", name, url, starts=polymarket.JSON), reference)
    asof = market.source.retrieved_at.astimezone(EASTERN).date()
    terms = read_terms(market.question, market.rules)
    reader = Reader(claude, market)
    contract = reader.contract(market)
    _check_market(market, terms, contract)
    proposal = _propose(market, terms, registry, raw, contract, reader)
    check_entry(proposal.entry, asof)
    reports, shared, sources, missing = read_reports(raw, asof, config.limits.oldest_days)
    entry = decide(market, proposal, lambda company: dtcc.found_as(reports, company))
    check_entry(entry, asof)
    book = polymarket.read_book(raw, market)

    body, tbill_source = raw.get("fred", "DGS1.csv", rates.URL.format("DGS1"), starts=b"observation_date")
    tbill, tbill_day = rates.latest_yield(body, asof)
    trades = dtcc.settle_signs(dtcc.company_trades(reports, entry.company, asof, tbill, shared))

    years = (entry.cutoff - asof).days / 365
    growth = costs.growth(tbill, years)
    est = estimate(select(trades, entry.cutoff, asof, config.limits), years, config.recoveries, tbill, config.base)
    others, gaps, index_source = _fallbacks(manual.get(entry.company.key, Manual()), raw, asof, years, config)
    from_cds = fallback.cds_method(est)
    methods = ([from_cds] if from_cds else []) + others
    company, unfiled = edgar.load(raw, entry.company, asof) if with_filings else (None, ["Company figures: not read for the daily log"])
    page = lambda f: raw.get("sec", f"8k_{f.accession}.htm", f.url, final=True, keep_failure=True)[0]
    events = reader.filings([f for f in (company and company.filings) or [] if f.watch], page)
    ratios = config.ratios[entry.kind]
    rewards = _rewards(market, book, raw)
    if rewards.problem:
        gaps = gaps + [f"Holding rewards: {rewards.problem}"]
    sides = tuple(_side(name, book, market.fee_rate, growth, methods[0] if methods else None, ratios, config, rewards, years) for name in ("NO", "YES"))
    result = Result(config=config, entry=entry, market=market, terms=terms, book=book, asof=asof, years=years, tbill=tbill, tbill_day=tbill_day,
                  tbill_source=tbill_source, growth=growth, trades=trades, dtcc_sources=sources, dtcc_missing=missing, dtcc_names=dtcc.found_as(reports, entry.company), estimate=est,
                  methods=methods, company=company, index_source=index_source, rewards=rewards, sides=sides, warnings=_warnings(market, terms, entry, proposal, contract), missing=gaps + unfiled,
                  contract=contract, events=tuple(events))
    case = reader.case(facts_of(result)) if claude else None
    return replace(result, case=case, missing=result.missing + reader.missing)
