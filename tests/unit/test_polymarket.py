import json
from datetime import date

import pytest

from cdspoly.sources import polymarket as pm

CONDITION = "0x01eb9fad0f4890eca99ef657375fba5273000000000000000000000000000000"


def listing(**changes):
    """Shape of a Gamma market, from the Southwest market read on 26 December 2026."""
    return {"id": "7995623", "question": "Will Southwest Airlines file for bankruptcy by December 31, 2027?", "conditionId": CONDITION,
            "slug": "will-southwest-airlines-file-for-bankruptcy-by-december-31-2027", "endDate": "2028-01-01T04:59:00Z", "closed": False,
            "outcomes": '["Yes", "No"]', "clobTokenIds": '["111", "222"]', "description": "This market will resolve to “Yes” if a qualifying filing occurs.",
            "feesEnabled": True, "feeSchedule": {"exponent": 1, "rate": 0.05, "takerOnly": True, "rebateRate": 0.25}, "version": "v2",
            "volumeNum": 1000.9, "holdingRewardsEnabled": False, **changes}


@pytest.mark.parametrize("text, reference", [
    ("https://polymarket.com/event/which-airlines-will-file/will-southwest-file", ("market", "will-southwest-file")),
    ("https://polymarket.com/event/which-airlines-will-file?tid=17", ("event", "which-airlines-will-file")),
    ("https://polymarket.com/pt/event/which-airlines-will-file", ("event", "which-airlines-will-file")),
    ("polymarket.com/market/will-southwest-file", ("market", "will-southwest-file")),
    ("will-southwest-file", ("slug", "will-southwest-file")),
    (CONDITION, ("condition", CONDITION)), ("7995623", ("id", "7995623")), (" 7995623 ", ("id", "7995623")), ("4" * 75, ("token", "4" * 75))])
def test_accepts_a_url_a_slug_or_an_id(text, reference):
    assert pm.parse_reference(text) == reference


@pytest.mark.parametrize("text", ["https://example.com/event/x", "two words", ""])
def test_rejects_text_that_is_not_a_market_reference(text):
    with pytest.raises(pm.BadReference):
        pm.parse_reference(text)


def test_the_utc_end_date_is_read_as_a_us_eastern_date():
    assert pm.parse_market(listing()).api_end == date(2027, 12, 31)


def test_tokens_follow_the_outcome_labels_not_their_position():
    market = pm.parse_market(listing(outcomes='["No", "Yes"]'))
    assert (market.yes_token, market.no_token) == ("222", "111")


def test_control_characters_in_the_question_never_reach_the_terminal():
    assert pm.parse_market(listing(question="Will\x1b[2J X\u202e default?")).question == "Will[2J X default?"


def test_a_market_without_yes_and_no_outcomes_is_refused():
    with pytest.raises(pm.UnsupportedMarket):
        pm.parse_market(listing(outcomes='["Over", "Under"]'))


@pytest.mark.parametrize("change, rate", [
    ({}, 0.05), (dict(feesEnabled=False), 0.0), (dict(feeSchedule={"exponent": 1, "rate": 0, "takerOnly": True, "rebateRate": 0}), 0.0)])
def test_the_fee_comes_from_the_market(change, rate):
    assert pm.parse_market(listing(**change)).fee_rate == rate


@pytest.mark.parametrize("change", [dict(feeSchedule=None), dict(feeSchedule={"exponent": 2, "rate": 0.05})])
def test_an_unknown_fee_formula_stops_instead_of_guessing(change):
    with pytest.raises(pm.UnsupportedMarket):
        pm.parse_market(listing(**change))


def test_book_prices_become_numbers_whatever_their_order():
    book = pm.parse_book({"bids": [{"price": "0.001", "size": "573.65"}, {"price": "0.1", "size": "340"}], "asks": [{"price": "0.999", "size": "5"}, {"price": "0.108", "size": "80"}]})
    assert (book.best_bid, book.best_ask) == (0.1, 0.108)


def test_an_empty_side_has_no_best_price():
    book = pm.parse_book({"bids": [], "asks": [{"price": "0.108", "size": "80"}]})
    assert book.best_bid is None


def answers(**pages):
    """A stand-in for the network: returns the page whose key appears in the URL, or an empty list."""
    def get(url, name):
        return next((json.dumps(body).encode() for key, body in pages.items() if key.replace("_", "-") in url), b"[]"), None
    return get


def test_an_event_with_several_markets_asks_which_one():
    event = {"slug": "airlines", "markets": [listing(slug="southwest"), listing(slug="jetblue")]}
    with pytest.raises(pm.ChooseMarket) as problem:
        pm.find_market(answers(events=event), "https://polymarket.com/event/airlines")
    assert "southwest" in str(problem.value) and "jetblue" in str(problem.value)


def test_an_event_with_one_market_needs_no_choice():
    event = {"slug": "airlines", "markets": [listing(slug="southwest")]}
    assert pm.find_market(answers(events=event), "https://polymarket.com/event/airlines").slug == "southwest"


def test_an_unknown_market_is_reported():
    with pytest.raises(pm.MarketNotFound):
        pm.find_market(answers(), "no-such-market")


# ---------- looking a market up ----------
def gamma(pages):
    """Answers with the first page whose text is in the address, else an empty list."""
    asked = []

    def get(url, name):
        asked.append(url)
        return json.dumps(next((page for part, page in pages.items() if part in url), [])).encode(), None
    return get, asked


@pytest.mark.parametrize("text, query", [("7995623", "markets?id=7995623"), ("4" * 75, "markets?clob_token_ids=" + "4" * 75)])
def test_a_number_is_looked_up_as_a_market_or_token_id(text, query):
    get, _ = gamma({query: [listing()]})
    assert pm.find_market(get, text).slug == listing()["slug"]


def test_an_event_with_several_markets_offers_the_open_ones():
    get, _ = gamma({"events?slug=airlines": [{"markets": [listing(slug="a", question="Will A file?"), listing(slug="b", question="Will B file?", closed=True), listing(slug="c", question="Will C file?")]}]})
    with pytest.raises(pm.ChooseMarket) as problem:
        pm.find_market(get, "https://polymarket.com/event/airlines")
    assert problem.value.options == (("a", "Will A file?"), ("c", "Will C file?"))


# ---------- holding rewards ----------
DOCS = """## Positions\n\nYes wins | \\$1.00 | +\\$0.60 per position (150%)\n\n### Holding Rewards\n
Polymarket pays Holding Rewards at a **5% annualized rate** based on the total value of your positions in eligible markets. The rate is variable.\n
### Example\n\nBought at 40%\n"""


@pytest.mark.parametrize("change, pays", [({}, False), (dict(holdingRewardsEnabled=True), True), (dict(holdingRewardsEnabled=None), None), (dict(holdingRewardsEnabled="yes"), None)])
def test_whether_a_market_pays_holding_rewards_comes_from_the_market(change, pays):
    assert pm.parse_market(listing(**change)).holding_rewards is pays


def test_a_market_that_does_not_say_whether_it_pays_rewards_is_unknown_not_no():
    page = listing()
    del page["holdingRewardsEnabled"]
    assert pm.parse_market(page).holding_rewards is None


@pytest.mark.parametrize("written, rate", [("**5% annualized rate**", 0.05), ("**3.25% annualized rate**", 0.0325), ("4% annualized", 0.04)])
def test_the_reward_rate_is_read_from_polymarkets_page(written, rate):
    assert pm.read_reward_rate(DOCS.replace("**5% annualized rate**", written)) == pytest.approx(rate)


@pytest.mark.parametrize("page", ["", "<html>blocked</html>", DOCS.replace("5% annualized", "variable"), DOCS.replace("eligible markets.", "eligible markets, or a 7% annualized rate for some."),
                                  DOCS.replace("### Holding Rewards", "### Savings"), DOCS.replace("5%", "55%")])
def test_a_page_without_one_believable_rate_gives_none(page):
    assert pm.read_reward_rate(page) is None


@pytest.mark.parametrize("bids, asks, middle", [([(0.1, 5), (0.09, 5)], [(0.108, 5)], 0.104), ([], [(0.108, 5)], None), ([(0.1, 5)], [], None)])
def test_the_middle_price_needs_both_sides(bids, asks, middle):
    assert pm.Book(bids, asks).middle == (middle if middle is None else pytest.approx(middle))
