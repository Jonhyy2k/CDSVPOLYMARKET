"""cdspoly predict: does the gap say where Polymarket goes next? Checked on made-up days whose answer is known."""
import random
import sqlite3
from datetime import date, datetime, timedelta, timezone

import openpyxl
import pytest

from cdspoly import cli, predict
from cdspoly.predict import Fit, answer, average, fit, moves, separate_periods, spread_error
from cdspoly.store import History

START, CUTOFF = date(2026, 1, 1), date(2030, 1, 1)


def row(n, price, odds, company="a", market=None, trades=1, last=0.1, cutoff=CUTOFF):
    return dict(asof=(START + timedelta(days=n)).isoformat(), market_slug=market or f"will-{company}", company=company, cutoff=cutoff.isoformat(), confirmed=0,
                mid=price, odds=odds, trades_24h=trades, last_trade=last)


def follows(pull, companies="abcd", days=120, noise=0.0, seed=1):
    """Markets that each day go the same part of the way to CDS, so that 5 days on they went `pull` of today's gap."""
    rng, rows = random.Random(seed), []
    for n, company in enumerate(companies):
        level = [0.10 + 0.05 * n + rng.uniform(-0.03, 0.03) for _ in range(5)]
        for day in range(days):
            odds = rng.uniform(0.02, 0.4)
            rows.append(row(day, level[day % 5] + rng.gauss(0, noise), odds, company))
            level[day % 5] += pull * (odds - level[day % 5])
    return rows


def main_fit(rows, h=5, **how):
    return fit([m for m in moves(rows, h, **how) if m.traded], h)


def test_the_slope_is_the_part_of_the_gap_that_closes():
    found = main_fit(follows(0.2))
    assert found.slope == pytest.approx(0.2) and found.days == 4 * 115 and found.companies == 4


def test_a_market_that_ignores_cds_has_a_range_around_zero():
    rng = random.Random(3)
    rows, price = [], {}
    for company in "abcdef":
        price = 0.2
        for day in range(200):
            rows.append(row(day, price, rng.uniform(0.1, 0.3), company))
            price += rng.gauss(0, 0.002)
    found = main_fit(rows)
    assert found.low < 0 < found.high


def test_the_error_matches_one_worked_by_hand():
    """x = 0, 1, 2, 3 and y = 0, 1, 1, 3: slope 0.9, residuals 0.1, 0.2, -0.7, 0.4."""
    x, left = [[1, 0], [1, 1], [1, 2], [1, 3]], [0.1, 0.2, -0.7, 0.4]
    assert spread_error(x, left, [1, 2, 3, 4]) == pytest.approx((2 * 0.515 / 25) ** 0.5)
    assert spread_error(x, left, [1, 1, 2, 2]) == pytest.approx((3 * 0.125 / 25) ** 0.5)


def test_the_wider_of_the_two_ranges_is_kept():
    """All companies are hit in the same months, so months give the wider range."""
    rng, rows = random.Random(5), []
    for month in range(8):
        shock = rng.gauss(0, 0.05)
        for company in "abcdefghij":
            rows += [row(month * 31, 0.2, 0.2 + shock + rng.gauss(0, 0.001), company), row(month * 31 + 5, 0.2 + rng.gauss(0, 0.001) + abs(shock), None, company)]
    found = main_fit(rows)
    assert found.grouped_by == "month" and found.high - found.low > 0


def test_no_range_from_two_companies():
    found = main_fit(follows(0.2, companies="ab", noise=0.001))
    assert found.slope is not None and (found.error, found.low, found.high) == (None, None, None)


def test_a_gap_that_never_changes_has_no_slope():
    assert main_fit([row(n, 0.1, 0.2, c) for n in range(20) for c in "abc"]).slope is None
    assert fit([], 5).slope is None


def test_which_days_count():
    rows = [row(0, 0.5, 0.2, last=None, trades=0), row(1, 0.3, 0.2, trades=0), row(2, 0.3, None), row(3, 0.3, 0.2), row(4, None, 0.2),
            row(5, 0.2, 0.2), row(6, 0.25, 0.2, trades=0), row(8, 0.1, 0.2)]
    found = moves(rows, 5)
    assert [(m.asof.day, m.traded, m.traded_later) for m in found] == [(2, False, False), (4, True, True)]        # nobody had traded on the 1st; no price on the 9th for others
    assert found[1].change == pytest.approx(-0.2) and found[1].gap == pytest.approx(-0.1)


def test_days_of_another_market_are_never_mixed_in():
    assert moves([row(0, 0.1, 0.2, "a"), row(5, 0.3, 0.2, "b")], 5) == []


def test_a_stray_price_looks_like_following_until_the_move_starts_a_day_later():
    rng = random.Random(7)
    rows = [row(day, 0.2 + rng.gauss(0, 0.02), 0.25, company) for company in "abcdef" for day in range(150)]
    assert main_fit(rows).slope > 0.8 and main_fit(rows).low > 0
    later = main_fit(rows, wait=1)
    assert later.low < 0 < later.high and abs(later.slope) < 0.15


def test_cds_must_add_something_to_the_price():
    """The price goes back to 20% whatever CDS says. The gap alone looks useful; CDS next to the price does not."""
    rng, rows = random.Random(9), []
    for company in "abcdef":
        price = 0.2
        for day in range(200):
            rows.append(row(day, price, rng.uniform(0.15, 0.25), company))
            price += 0.2 * (0.2 - price) + rng.gauss(0, 0.02)
    assert main_fit(rows).low > 0
    apart = fit(moves(rows, 5, wait=1), 5, apart=True)
    assert apart.low < 0 < apart.high


def test_time_passing_is_not_counted_as_a_move():
    """10% with 100 days left becomes 1 - 0.9 ** 0.95 five days on if nothing happens."""
    cutoff = START + timedelta(days=100)
    price = lambda n: 1 - 0.9 ** ((100 - n) / 100)
    rows = [row(n, price(n), 0.05, cutoff=cutoff) for n in range(0, 95)]
    assert moves(rows, 5)[0].change == pytest.approx((1 - 0.9 ** 0.95) - 0.1)
    assert all(m.change == pytest.approx(0, abs=1e-12) for m in moves(rows, 5, timeless=True))
    assert all(m.change == pytest.approx(0, abs=1e-12) for m in moves(rows, 5, wait=1, timeless=True))


def test_separate_periods_do_not_overlap():
    found = moves([row(n, 0.1, 0.2, c) for c in "ab" for n in range(17)], 5)
    assert separate_periods(found, 5) == 6          # days 0, 5 and 10 of each company


def test_two_markets_of_one_company_share_its_periods():
    found = moves([row(n, 0.1, 0.2, "a", market) for market in ("x", "y") for n in range(6)], 5)
    assert separate_periods(found, 5) == 1


def test_the_mean_of_the_companies():
    """0.1, 0.2 and 0.3: mean 0.2, error 0.1 / 3 ** 0.5, and t = 4.303 with two degrees of freedom."""
    one = lambda s: Fit(slope=s, days=20, companies=1, periods=4)
    found = average([one(0.1), one(0.2), one(0.3)])
    assert (found.slope, found.error) == (pytest.approx(0.2), pytest.approx(0.1 / 3 ** 0.5))
    assert found.low == pytest.approx(0.2 - 4.303 * 0.1 / 3 ** 0.5, abs=1e-3)
    assert average([one(0.1), one(0.2)]).low is None and average([]).slope is None


def ranged(low, high):
    return Fit(slope=(low + high) / 2, error=1, low=low, high=high, days=50, companies=5, periods=9)


@pytest.mark.parametrize("main, checks, start", [
    (ranged(0.1, 0.3), {"x": ranged(0.05, 0.2)}, "SHOWN"),
    (ranged(0.1, 0.3), {"x": ranged(0.05, 0.2), "second check": ranged(-0.1, 0.2)}, "NOT SHOWN"),
    (ranged(0.1, 0.3), {"x": Fit(slope=0.2, days=9, companies=2, periods=2)}, "NOT SHOWN"),
    (ranged(-0.1, 0.3), {"x": ranged(0.05, 0.2)}, "NOT SHOWN"),
    (ranged(-0.3, -0.1), {}, "AWAY FROM CDS"),
    (Fit(slope=0.2, days=9, companies=2, periods=2), {}, "NOT SHOWN")])
def test_the_answer_needs_every_check(main, checks, start):
    text = answer(main, checks)
    assert text.startswith(start)
    assert ("second check" in text) == ("second check" in checks)


def save(home, rows):
    full = [dict(kind="bankruptcy", market_day=0, mid_time=None, last_trade_time=None, odds_by_recovery=None, spread=None, grade="A", dated=None, flags=None, trade_ids=None,
                 tbill=0.04, dtcc_days_missing=0, missing=None, method="m", rebuilt_at="2026-12-26T20:00:00+00:00") | r for r in rows]
    History(home / "data" / "cdspoly.sqlite").save_rebuilt(full)


def no_network(url):
    raise AssertionError(f"asked for {url}")


@pytest.fixture
def run(home, capsys):
    def go():
        code = cli.main(["predict"], home=home, fetch=no_network, clock=lambda: datetime(2026, 12, 26, 20, tzinfo=timezone.utc))
        out, err = capsys.readouterr()
        return code, out + err
    return go


def test_the_command_reports_the_sample_with_the_result(run, home):
    save(home, follows(0.2, noise=0.0005))
    code, text = run()
    assert code == 0
    five = text.split("5 days ahead")[1].split("20 days ahead")[0]
    assert "460 days" in five and "4 companies" in five and "92 separate" in five
    assert "Without a" in five and "The move from the next day" in five and "Each company counting the same" in five


def test_the_workbook_holds_every_day_of_the_main_test(run, home):
    save(home, follows(0.2, days=60))
    _, text = run()
    path = home / "reports" / "2026-12-26" / "gap_test.xlsx"
    assert str(path) in text
    book = openpyxl.load_workbook(path)
    assert book.sheetnames == ["Result", "Days"]
    assert book["Days"].max_row == 1 + 4 * 55 + 4 * 40
    assert book["Result"]["C2"].value == pytest.approx(0.2)


def test_without_rebuilt_days_it_says_what_to_run(run):
    code, text = run()
    assert code == 1 and "cdspoly rebuild" in text


def test_it_changes_nothing_in_the_database(run, home):
    save(home, follows(0.2, days=30))
    path = home / "data" / "cdspoly.sqlite"
    dump = lambda: list(sqlite3.connect(path).iterdump())
    before = dump()
    run()
    assert dump() == before
