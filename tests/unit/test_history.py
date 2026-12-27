import sqlite3
from datetime import timedelta

import pytest
from test_polymarket import listing
from test_report import FOUR_PERCENT, NOW, ONE_PERCENT, PAYS, SLUG, Web, quoted
from test_terms import FILING

from cdspoly.store import History

LATER = NOW + timedelta(days=1)


def rows(home, query):
    with sqlite3.connect(home / "data" / "cdspoly.sqlite") as db:
        db.row_factory = sqlite3.Row
        found = [dict(r) for r in db.execute(query)]
    db.close()
    return found


def test_a_report_stores_the_market_the_book_the_estimate_and_both_sides(report, home):
    report()
    assert [r["market_slug"] for r in rows(home, "select * from runs")] == [SLUG]
    market, = rows(home, "select * from markets")
    assert (market["best_bid"], market["best_ask"], market["fee_rate"]) == (0.1, 0.108, 0.05)
    assert len(rows(home, "select * from books where side = 'bid'")) == 21
    base, = rows(home, "select * from credit_estimates where recovery = 0.4")
    assert (base["method"], base["grade"], base["used"], base["odds"]) == ("CDS trades", "B", 1, pytest.approx(0.0167524, abs=1e-6))
    assert {r["side"]: r["verdict"] for r in rows(home, "select * from comparisons")} == {"NO": "ROBUST", "YES": "NO EDGE"}


def test_a_second_run_adds_a_run_but_does_not_repeat_the_trades(report, home):
    report()
    report(now=LATER)
    assert len(rows(home, "select * from runs")) == 2
    assert len(rows(home, "select * from cds_trades")) == 2


def test_a_trade_cancelled_later_is_updated(report, home):
    report()
    trade = ONE_PERCENT[0]["Dissemination Identifier"]
    assert rows(home, f"select rejected from cds_trades where trade_id = '{trade}'") == [{"rejected": None}]
    from dtcc_rows import follow_up
    web = Web(trades=ONE_PERCENT + [follow_up(ONE_PERCENT[0], "EROR")])
    for file in (home / "data" / "raw").rglob("*"):            # as if DTCC had republished the day
        if file.is_file() and "dtcc" in file.parts:
            file.unlink()
    report(web=web, now=LATER)
    assert rows(home, f"select rejected from cds_trades where trade_id = '{trade}'") == [{"rejected": "cancelled"}]


def test_an_offline_rebuild_is_not_a_new_observation(report, home):
    report()
    report(SLUG, "--offline", "2026-12-26")
    assert len(rows(home, "select * from runs")) == 1


def test_a_refused_market_is_not_stored(report, home):
    report("will-hertz-file-for-bankruptcy")
    assert not (home / "data" / "cdspoly.sqlite").exists()


def test_past_runs_come_back_oldest_first_and_stop_before_the_given_time(report, home):
    for hours in (0, 24, 48):
        report(now=NOW + timedelta(hours=hours))
    past = History(home / "data" / "cdspoly.sqlite").past(SLUG, before=NOW + timedelta(hours=48))
    assert [p.time for p in past] == [NOW, LATER]
    assert (past[0].bid, past[0].ask, past[0].odds, past[0].grade, past[0].no, past[0].yes) == (
        0.1, 0.108, pytest.approx(0.0167524, abs=1e-6), "B", "ROBUST", "NO EDGE")


def test_a_run_without_odds_is_kept_with_gaps(report, home):
    report(web=Web(trades=[], bids=[]))
    past, = History(home / "data" / "cdspoly.sqlite").past(SLUG, before=LATER)
    assert (past.bid, past.odds, past.grade, past.no) == (None, None, None, "NO VERDICT")


def test_no_history_yet(tmp_path):
    assert History(tmp_path / "none.sqlite").past(SLUG, before=NOW) == []


def test_history_follows_the_base_recovery_in_the_settings(report, home):
    config = home / "config.yaml"
    config.write_text(config.read_text(encoding="utf-8").replace("base: 0.40", "base: 0.20"), encoding="utf-8")
    report()
    past, = History(home / "data" / "cdspoly.sqlite").past(SLUG, before=LATER)
    assert past.odds == pytest.approx(0.0125913, abs=1e-6)              # 1 - exp(-0.01 * 370/365 / 0.8)


def test_the_rewards_of_a_market_and_the_verdict_with_them_are_stored(report, home):
    report(web=Web(market=PAYS, trades=FOUR_PERCENT))
    no, yes = rows(home, "select * from rewards order by side")
    assert (no["side"], no["pays"], no["rate"], no["verdict"]) == ("NO", 1, 0.05, "ROBUST")
    assert no["reward"] == pytest.approx(0.045414, abs=1e-5) and no["excess"] == pytest.approx(0.0355, abs=1e-4)
    assert yes["verdict"] == "NO EDGE"
    assert {r["side"]: r["verdict"] for r in rows(home, "select * from comparisons")} == {"NO": "NO EDGE", "YES": "NO EDGE"}      # the main verdict does not move


@pytest.mark.parametrize("enabled, pays, reward", [(False, 0, 0.0), (None, None, None)])
def test_no_rewards_and_not_known_are_stored_differently(report, home, enabled, pays, reward):
    report(web=Web(market=listing(description=FILING, holdingRewardsEnabled=enabled)))
    assert [(r["pays"], r["rate"], r["reward"]) for r in rows(home, "select * from rewards")] == [(pays, None, reward)] * 2
