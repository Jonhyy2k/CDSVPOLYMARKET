"""cdspoly log: one stored observation per confirmed market per US day. Only the network is replaced."""
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from test_polymarket import listing
from test_report import CONFIG, NOW, REGISTRY, SLUG, Web
from test_terms import BROAD, FILING

from cdspoly import cli
from cdspoly.http import SourceUnavailable
from cdspoly.store import History

SECOND = "will-southwest-default-before-2028"
BOTH = REGISTRY.replace("cutoff: 2027-12-31, confirmed: false", "cutoff: 2027-12-31, confirmed: true")


class Two(Web):
    """Both Southwest markets. `broken` is text in an address that cannot be reached. Every address asked for is kept."""

    def __init__(self, broken=None):
        super().__init__()
        self.broken, self.asked = broken, []

    def __call__(self, url):
        self.asked.append(url)
        if self.broken and self.broken in url:
            raise SourceUnavailable(f"could not be reached: {self.broken}")
        if "gamma-api" in url:
            pages = {SLUG: listing(description=FILING, holdingRewardsEnabled=True), SECOND: listing(holdingRewardsEnabled=True, slug=SECOND, question="Will Southwest default before 2028?", description=BROAD)}
            return json.dumps([m for slug, m in pages.items() if slug in url]).encode()
        return super().__call__(url)


@pytest.fixture
def log(home, capsys):
    (home / "registry.yaml").write_text(BOTH, encoding="utf-8")

    def run(web=None, now=NOW):
        code = cli.main(["log"], home=home, fetch=web or Two(), clock=lambda: now)
        out, err = capsys.readouterr()
        return code, out + err
    return run


def rows(home, query):
    db = sqlite3.connect(home / "data" / "cdspoly.sqlite")
    try:
        return db.execute(query).fetchall()
    finally:
        db.close()


LOGGED = "select asof, market_slug from log order by asof, market_slug"


def test_every_confirmed_market_is_logged_with_its_quotes_and_odds(log, home):
    code, text = log()
    assert code == 0
    assert rows(home, LOGGED) == [("2026-12-26", SLUG), ("2026-12-26", SECOND)]
    joined = "select m.best_bid, m.best_ask, e.odds, e.grade from log join markets m using (run_id) join credit_estimates e using (run_id) where e.used and e.base"
    assert rows(home, joined) == [(0.1, 0.108, pytest.approx(0.0167524, abs=1e-6), "B")] * 2
    assert "2 logged" in text


def test_an_unconfirmed_market_is_left_out_and_counted(log, home):
    (home / "registry.yaml").write_text(REGISTRY, encoding="utf-8")
    code, text = log()
    assert (code, rows(home, LOGGED)) == (0, [("2026-12-26", SLUG)])
    assert "1 not confirmed" in text


def test_a_second_run_on_the_same_day_adds_nothing_and_asks_nobody(log, home):
    log()
    code, text = log(web=lambda url: pytest.fail("used the network"), now=NOW + timedelta(hours=3))
    assert code == 0 and "2 already logged" in text
    assert len(rows(home, "select * from runs")) == 2


def test_the_day_is_the_us_day(log, home):
    log(now=datetime(2026, 12, 27, 3, 0, tzinfo=timezone.utc))              # 22:00 on the 26th in New York
    log(now=datetime(2026, 12, 27, 19, 0, tzinfo=timezone.utc))
    assert [asof for asof, _ in rows(home, LOGGED)] == ["2026-12-26"] * 2 + ["2026-12-27"] * 2


def test_a_report_made_by_hand_is_not_the_days_observation(log, report, home):
    report()
    log()
    assert len(rows(home, LOGGED)) == 2
    assert len(rows(home, "select * from runs")) == 3


def test_one_failure_does_not_stop_the_others_and_is_tried_again(log, home):
    code, text = log(web=Two(broken=SLUG))
    assert code == 1
    assert rows(home, LOGGED) == [("2026-12-26", SECOND)]
    assert "could not be reached" in text and SLUG in text
    assert [(slug, "could not be reached" in reason) for slug, reason in rows(home, "select market_slug, reason from log_failures")] == [(SLUG, True)]
    assert log(now=NOW + timedelta(hours=1))[0] == 0
    assert len(rows(home, LOGGED)) == 2


def test_a_source_that_is_down_is_asked_once_not_once_per_market(log):
    web = Two(broken="DGS1")
    assert log(web=web)[0] == 1
    assert sum("DGS1" in url for url in web.asked) == 1


def test_shared_pages_are_fetched_once_and_the_sec_is_left_alone(log):
    web = Two()
    log(web=web)
    assert len(web.asked) == len(set(web.asked))
    assert not any("sec.gov" in url for url in web.asked)


def test_the_reward_rate_is_read_once_and_stored_for_each_market(log, home):
    web = Two()
    log(web=web)
    assert sum("docs.polymarket.com" in url for url in web.asked) == 1
    assert rows(home, "select pays, rate, count(*) from rewards group by 1, 2") == [(1, 0.05, 4)]


def test_a_market_past_its_cutoff_is_finished_not_failed(log, home):
    code, text = log(web=lambda url: pytest.fail("used the network"), now=datetime(2028, 1, 3, tzinfo=timezone.utc))
    assert code == 0 and "finished" in text


def test_a_closed_market_is_finished_not_failed(log, home):
    good = Two()

    def web(url):
        return json.dumps([listing(description=FILING, closed=True)]).encode() if SLUG in url and "gamma" in url else good(url)
    code, text = log(web=web)
    assert code == 0 and "finished" in text
    assert rows(home, LOGGED) == [("2026-12-26", SECOND)]


def test_nothing_confirmed_says_what_to_do(log, home):
    (home / "registry.yaml").write_text(REGISTRY.replace("confirmed: true", "confirmed: false"), encoding="utf-8")
    code, text = log()
    assert code == 1 and "run.py confirm" in text


def test_no_report_files_are_written(log, home):
    log()
    assert not (home / "reports").exists()


def test_each_run_leaves_a_line_in_the_log_file(log, home):
    log()
    log(web=Two(broken=SLUG), now=NOW + timedelta(days=1))
    lines = (home / "data" / "log.txt").read_text(encoding="utf-8").splitlines()
    assert "2 logged" in lines[0] and any("could not be reached" in l for l in lines[1:])


def test_a_change_of_settings_is_visible_in_the_log(log, home):
    log()
    (home / "config.yaml").write_text(CONFIG.replace("used: 5", "used: 3"), encoding="utf-8")
    log(now=NOW + timedelta(days=1))
    log(now=NOW + timedelta(days=2))
    first, second, third = [m for m, in rows(home, "select distinct method || asof from log order by asof")]
    assert first[:-10] != second[:-10] == third[:-10]


def test_two_logs_at_the_same_moment_store_one_observation(log, home, monkeypatch):
    log()
    monkeypatch.setattr(History, "logged", lambda self, asof: set())        # the second had looked before the first was done
    code, text = log()
    assert code == 0 and "2 already logged" in text
    assert len(rows(home, LOGGED)) == 2 and len(rows(home, "select * from runs")) == 2


def test_a_logged_day_can_be_rebuilt_offline(log, report):
    log()
    code, text, _ = report(SLUG, "--offline", "2026-12-26", web=lambda url: pytest.fail("used the network"))
    assert code == 0 and "VERDICT" in text


# ---------- nobody watches a scheduled run, so a problem must leave a trace ----------
def log_file(home):
    return (home / "data" / "log.txt").read_text(encoding="utf-8")


def test_an_unexpected_error_in_one_market_does_not_stop_the_others(log, home):
    good = Two()

    def web(url):
        return b'[{"slug": 7}]' if "gamma" in url and SLUG in url else good(url)
    code, text = log(web=web)
    assert code == 1
    assert rows(home, LOGGED) == [("2026-12-26", SECOND)]
    assert SLUG in log_file(home)


def test_broken_settings_reach_the_log_file(log, home):
    (home / "registry.yaml").write_text("not: [valid", encoding="utf-8")
    code, _ = log()
    assert code == 1 and "registry.yaml" in log_file(home)


def test_nothing_confirmed_reaches_the_log_file(log, home):
    (home / "registry.yaml").write_text(REGISTRY.replace("confirmed: true", "confirmed: false"), encoding="utf-8")
    log()
    assert "run.py confirm" in log_file(home)


def test_the_log_runs_without_a_console(log, home, monkeypatch):
    import sys
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    assert cli.main(["log"], home=home, fetch=Two(), clock=lambda: NOW) == 0
    monkeypatch.undo()
    assert len(rows(home, LOGGED)) == 2
