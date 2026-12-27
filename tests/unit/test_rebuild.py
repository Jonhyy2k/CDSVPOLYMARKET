"""cdspoly rebuild: past gaps from public history, using only what was known on each day. Only the network is replaced."""
import json
import sqlite3
from datetime import date, datetime, timedelta, timezone

import openpyxl
import pytest
from dtcc_rows import follow_up
from test_log import SECOND, Two
from test_report import NOW, ONE_PERCENT, SLUG, quoted

from cdspoly import cli
from cdspoly.registry import load_registry
from cdspoly.sources import dtcc


def at(day, hour):
    return int(datetime(2026, 12, day, hour, tzinfo=timezone.utc).timestamp())


def point(day, hour, price, width=10800):
    return {"timestamp": at(day, hour), "price": price, "resolution_seconds": width}


def fill(day, hour, price, outcome="Yes"):
    return {"timestamp": at(day, hour), "price": price, "size": 10.0, "token_id": {"Yes": "111", "No": "222"}[outcome], "side": "BUY"}


PRICES = [point(16, 12, 0.5)] + [point(d, h, d / 100 + h / 10000) for d in range(17, 27) for h in (18, 21)] + [point(26, 19, 0.99, 0)]


class Past(Two):
    def __init__(self, prices=PRICES, fills=(), trades=None, broken=None):
        super().__init__(broken)
        self.prices, self.fills = prices, list(fills)
        if trades is not None:
            self.trades = trades

    def __call__(self, url):
        if "prices-history" in url or "/v2/trades" in url:
            self.asked.append(url)
            rows = self.prices if "prices-history" in url else self.fills
            return json.dumps({"data": rows, "pagination": {"has_more": False, "next_cursor": None}}).encode()
        if "DGS1" in url:
            return b"observation_date,DGS1\n2026-12-10,4.74\n"
        return super().__call__(url)


@pytest.fixture
def rebuild(home, capsys):
    def run(web=None, now=NOW):
        code = cli.main(["rebuild"], home=home, fetch=web or Past(), clock=lambda: now)
        out, err = capsys.readouterr()
        return code, out + err
    return run


def days(home, slug=SLUG):
    db = sqlite3.connect(home / "data" / "cdspoly.sqlite")
    db.row_factory = sqlite3.Row
    try:
        return {r["asof"]: dict(r) for r in db.execute("select * from rebuilt where market_slug = ? order by asof", (slug,))}
    finally:
        db.close()


def test_every_day_from_the_first_price_to_yesterday(rebuild, home):
    code, _ = rebuild()
    assert code == 0
    found = days(home)
    assert list(found) == [f"2026-12-{d}" for d in range(16, 26)]
    assert [found[d]["market_day"] for d in list(found)[:3]] == [0, 1, 2]


def test_the_price_is_the_one_at_nine_in_the_evening_utc(rebuild, home):
    rebuild()
    day = days(home)["2026-12-20"]
    assert (day["mid"], day["mid_time"]) == (pytest.approx(0.2021), "2026-12-20T21:00:00+00:00")


def test_an_earlier_price_that_day_is_used_with_its_own_time_and_an_older_one_is_not(rebuild, home):
    rebuild(Past(prices=[point(16, 12, 0.3), point(20, 3, 0.2)]))
    found = days(home)
    assert (found["2026-12-16"]["mid"], found["2026-12-16"]["mid_time"]) == (0.3, "2026-12-16T12:00:00+00:00")
    assert found["2026-12-18"]["mid"] is None and "no Polymarket price" in found["2026-12-18"]["missing"]
    assert found["2026-12-20"]["mid"] == 0.2


def test_cds_trades_count_from_the_day_after_they_were_published(rebuild, home):
    """The trades are from the 16th and 17th, and in the file of the 18th."""
    rebuild()
    found = days(home)
    assert found["2026-12-18"]["odds"] is None and "no usable CDS trade" in found["2026-12-18"]["missing"]
    assert found["2026-12-19"]["odds"] == pytest.approx(0.0171, abs=2e-4)
    assert found["2026-12-19"]["missing"] is None


def test_the_odds_are_the_ones_the_live_tool_gave_that_day(rebuild, report, home):
    report(now=NOW - timedelta(days=1))
    db = sqlite3.connect(home / "data" / "cdspoly.sqlite")
    live, = db.execute("select odds, spread, grade, trade_ids from credit_estimates where used and base").fetchall()
    db.close()
    rebuild()
    day = days(home)["2026-12-25"]
    assert (day["odds"], day["spread"], day["grade"], day["trade_ids"]) == live


def test_what_was_typed_in_later_is_not_used(rebuild, home):
    (home / "manual_inputs.yaml").write_text("""southwest:
  bond: {spread_bp: 100, detail: x, date: 2026-12-26, source: x, secured: false}
  rating: {bucket: BBB, detail: x, date: 2026-12-26, source: x}""", encoding="utf-8")
    rebuild(Past(trades=[quoted(0.01, package="TRUE")]))
    assert {d["odds"] for d in days(home).values()} == {None}


def test_a_trade_cancelled_later_still_counts_before_that(home):
    """Corrections are followed only up to the day being rebuilt."""
    cancel = follow_up(ONE_PERCENT[0], "EROR")
    rows = [(date(2026, 12, 18), r) for r in ONE_PERCENT] + [(date(2026, 12, 20), cancel)]
    company = load_registry(home / "registry.yaml")[SLUG].company
    kept = dtcc.relevant(rows, [company])
    usable = lambda last: [t for t in dtcc.company_trades(dtcc.latest_versions([r for d, r in kept if d <= last]), company, date(2026, 12, 21), 0.04) if t.rejected is None]
    assert (len(usable(date(2026, 12, 19))), len(usable(date(2026, 12, 20)))) == (2, 1)


def test_quiet_days_can_be_told_from_busy_ones(rebuild, home):
    rebuild(Past(fills=[fill(18, 9, 0.12), fill(18, 20, 0.86, "No"), fill(18, 22, 0.3), fill(24, 5, 0.2)]))
    found = days(home)
    assert (found["2026-12-17"]["trades_24h"], found["2026-12-17"]["last_trade"]) == (0, None)
    assert (found["2026-12-18"]["trades_24h"], found["2026-12-18"]["last_trade"]) == (2, pytest.approx(0.14))       # a NO at 0.86 is a YES at 0.14
    assert (found["2026-12-19"]["trades_24h"], found["2026-12-19"]["last_trade"]) == (1, 0.3)
    assert (found["2026-12-22"]["trades_24h"], found["2026-12-22"]["last_trade_time"]) == (0, "2026-12-18T22:00:00+00:00")


def test_the_rate_is_from_the_day_before(rebuild, home):
    good = Past()

    def web(url):
        return b"observation_date,DGS1\n2026-12-10,4.00\n2026-12-20,5.00\n" if "DGS1" in url else good(url)
    rebuild(web)
    found = days(home)
    assert (found["2026-12-20"]["tbill"], found["2026-12-21"]["tbill"]) == (0.04, 0.05)


def test_unconfirmed_markets_are_rebuilt_and_marked_and_foreign_ones_are_not(rebuild, home):
    rebuild()
    assert {d["confirmed"] for d in days(home).values()} == {1}
    assert {d["confirmed"] for d in days(home, SECOND).values()} == {0}
    assert days(home, "will-petrobras-file-for-bankruptcy") == {}


def test_running_again_replaces_the_rows_and_leaves_the_log_alone(rebuild, home):
    rebuild()
    rebuild(Past(prices=[point(d, 21, 0.4) for d in range(20, 26)]))
    assert {d["mid"] for d in days(home).values()} == {0.4} and len(days(home)) == 6
    db = sqlite3.connect(home / "data" / "cdspoly.sqlite")
    assert db.execute("select count(*) from log").fetchone() == db.execute("select count(*) from runs").fetchone() == (0,)
    db.close()


def test_a_market_that_cannot_be_read_does_not_stop_the_others(rebuild, home):
    code, text = rebuild(Past(broken=SLUG))
    assert code == 1 and "could not be reached" in text
    assert days(home) == {} and len(days(home, SECOND)) == 10


def test_history_that_does_not_fit_one_page_is_not_cut_short_quietly(rebuild, home):
    good = Past()

    def web(url):
        return json.dumps({"data": PRICES, "pagination": {"has_more": True, "next_cursor": "x"}}).encode() if "prices-history" in url and "cursor" not in url else good(url)
    code, _ = rebuild(web)
    assert code == 0 and any("cursor=x" in url for url in good.asked)


def test_the_result_can_be_opened_in_excel(rebuild, home):
    _, text = rebuild()
    path = home / "reports" / "2026-12-26" / "past_gaps.xlsx"
    assert str(path) in text
    book = openpyxl.load_workbook(path)
    assert book.sheetnames == ["Summary", "Daily"]
    daily = book["Daily"]
    assert daily.max_row == 1 + 20 and isinstance(daily["A2"].value, datetime)


def test_the_summary_counts_days_with_both_sides(rebuild):
    _, text = rebuild(Past(fills=[fill(21, 20, 0.2)]))
    line = next(l for l in text.splitlines() if SLUG[:40] in l)
    assert line.split()[1:4] == ["10", "7", "1"]            # days, with both a price and CDS odds, of those with a trade that day
