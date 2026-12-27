import re
from html.parser import HTMLParser

import pytest
from dtcc_rows import row
from test_polymarket import listing
from test_report import FOUR_PERCENT, PAYS, SLUG, SOUTHWEST, Web
from test_terms import BROAD, FILING


class Reader(HTMLParser):
    """Visible text, tags, and attributes of a page."""

    def __init__(self, source):
        super().__init__()
        self.words, self.tags, self.attributes, self.hidden = [], [], [], 0
        self.feed(source)
        self.text = re.sub(r"\s+", " ", " ".join(self.words))

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attributes += attrs
        self.hidden += tag == "style"

    def handle_endtag(self, tag):
        self.hidden -= tag == "style"

    def handle_data(self, data):
        if not self.hidden:
            self.words.append(data)


@pytest.fixture
def page(report, home):
    def build(slug=SLUG, **options):
        code, out, err = report(slug, **options)
        assert code == 0, err
        path = home / "reports" / "2026-12-26" / f"{slug}.html"
        assert str(path) in out
        return Reader(path.read_text(encoding="utf-8"))
    return build


def test_headline_gives_both_odds_in_one_sentence(page):
    text = page().text
    assert "Polymarket puts Southwest Airlines filing for bankruptcy by 31 Dec 2027 at 10.0% to 10.8%. Credit markets imply 1.68%." in text


def test_grade_verdicts_depth_and_missing_items_are_on_the_page(page):
    text = page().text
    assert "Grade B" in text and "TENOR_MISMATCH" in text
    assert "Buy NO ROBUST" in text and "Buy YES NO EDGE" in text
    assert "0.9045" in text and "0.9048" in text and "0.9074" in text and "$1,160" in text
    assert "What is missing" in text and "25 Dec 2026" in text
    assert "risk premium" in text and "not advice" in text


def test_every_source_has_its_time(page):
    text = page().text
    for site in ("gamma-api.polymarket.com", "clob.polymarket.com", "pddata.dtcc.com", "fred.stlouisfed.org"):
        assert site in text
    assert text.count("2026-12-26 19:50 UTC") >= 4


def test_contract_terms_come_with_their_quotes(page):
    slug = "will-southwest-default-before-2028"
    text = page(slug, web=Web(market=listing(slug=slug, question="Will Southwest default before 2028?", description=BROAD))).text
    assert "Southwest Airlines defaulting by 31 Dec 2027" in text
    assert "SUBSIDIARIES_COUNT" in text and "any Group Company" in text


def test_markup_in_the_question_is_shown_as_text(page):
    attack = "<script>alert(1)</script><img src=x onerror=alert(1)> bankruptcy by December 31, 2027?"
    found = page(web=Web(market=listing(question=attack, description=FILING)))
    assert "script" not in found.tags and "img" not in found.tags
    assert "<script>alert(1)</script>" in found.text


def test_the_page_loads_nothing_from_outside(page):
    found = page()
    assert not {"script", "link", "iframe", "img"} & set(found.tags)
    assert not [v for k, v in found.attributes if k == "src"]


def test_an_unsettled_payment_shows_both_odds(page):
    text = page(web=Web(trades=[row(**{**SOUTHWEST, "coupon": "0.05", "upfront": "116668.00000", "payment": "UFRO"})])).text
    assert re.search(r"Credit markets imply either 7\.\d\d% or \d+\.\d\d%, depending on who paid", text)
    assert "Buy NO NO VERDICT" in text


def test_an_impossible_recovery_gives_the_lowest_odds(page):
    text = page(web=Web(trades=[row(**{**SOUTHWEST, "coupon": "0.05", "notional": "2,000,000", "upfront": "1780922.00000", "payment": "UFRO"})])).text
    assert "Credit markets imply at least" in text


def test_no_evidence_and_no_orders_are_said_plainly(page):
    text = page(web=Web(trades=[], bids=[], asks=[])).text
    assert "Nobody is quoting" in text and "There is no usable credit evidence" in text


def test_company_figures_and_watched_filings(page):
    text = page().text
    assert "$3,600m" in text and "$5,887m" in text and "-$300m" in text
    assert "Debt payment accelerated" in text and "data.sec.gov" in text


def test_sources_link_to_the_full_address(page):
    links = [v for k, v in page().attributes if k == "href"]
    assert any(v.startswith("https://gamma-api.polymarket.com/markets?slug=") for v in links)
    assert any("DGS1" in v for v in links) and all(v.startswith("https://") for v in links)


def test_rewards_sit_under_each_verdict_with_the_rate_and_the_warning(page):
    text = page(web=Web(market=PAYS, trades=FOUR_PERCENT)).text
    verdict = text.split("Verdict", 1)[1].split("How good is")[0]
    assert verdict.index("NO EDGE") < verdict.index("with rewards") < verdict.index("ROBUST")
    assert "5% a year" in verdict and "change or stop" in verdict
    assert "Holding reward rate" in text.split("Sources")[-1]


def test_a_market_without_rewards_says_so_on_the_page(page):
    assert "This market pays no holding rewards" in page().text
