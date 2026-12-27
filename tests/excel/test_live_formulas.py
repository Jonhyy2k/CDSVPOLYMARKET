"""Opens real workbooks in Excel, changes the blue cells, and compares every result with the Python model run on the same settings.

Needs Windows and Excel. Run with: python -m pytest tests/excel
"""
import json
import subprocess
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from books import JETBLUE_ASKS, JETBLUE_BIDS
from dtcc_rows import row
from test_report import CONFIG, FOUR_PERCENT, NOW, PAYS, REGISTRY, REWARD_PAGE, SLUG, SOUTHWEST, Web, quoted

from cdspoly import pipeline
from cdspoly.manual import Bond, Manual, Rating
from cdspoly.registry import load_registry
from cdspoly.report import excel
from cdspoly.store import Past, Raw

pytestmark = pytest.mark.skipif(sys.platform != "win32" or not Path(r"C:\Program Files\Microsoft Office\root\Office16\EXCEL.EXE").exists(), reason="needs Excel")

upfront = lambda cash, **more: row(**{**SOUTHWEST, "coupon": "0.05", "upfront": f"{cash}.00000", "payment": "UFRO", **more})
RATING = Rating("BB", "BB+", date(2026, 12, 20), "agency")
STORIES = {
    "reported spreads": dict(web=Web()),
    "rewards change the verdict": dict(web=Web(market=PAYS, trades=FOUR_PERCENT)),
    "rewards, rate not known": dict(web=Web(market=PAYS, rewards=None)),
    "rewards, nobody bids": dict(web=Web(market=PAYS, bids=[])),
    "upfronts settled by other trades": dict(web=Web(trades=[quoted(0.046), upfront(116668), upfront(120000, executed="2026-12-17T15:00:00Z"), upfront(90000, executed="2026-12-18T15:00:00Z")])),
    "large upfronts, 60% impossible": dict(web=Web(trades=[upfront(1000000, notional="2,000,000", executed=f"2026-12-1{d}T15:00:00Z") for d in (6, 7, 8)], bids=JETBLUE_BIDS, asks=JETBLUE_ASKS)),
    "sign not settled": dict(web=Web(trades=[upfront(116668), upfront(120000, executed="2026-12-17T15:00:00Z")])),
    "40% impossible": dict(web=Web(trades=[upfront(1780922, notional="2,000,000")])),
    "own bond": dict(web=Web(market=PAYS, trades=[], bids=JETBLUE_BIDS, asks=JETBLUE_ASKS), manual=Manual(RATING, Bond(0.2123, "notes", date(2026, 12, 20), "news", False))),
    "rating only": dict(web=Web(trades=[]), manual=Manual(RATING)),
    "nothing at all, empty book": dict(web=Web(trades=[], bids=[], asks=[])),
}
EXCEL_DIED = ("0x800706BA", "0x800706BE", "0x80010108")      # it sometimes does when the computer is busy; tried once more
CHANGED = dict(base=0.35, levels=(0.1, 0.35, 0.55), ratios=(0.4, 0.8, 1.3), sizes=(50, 750, 5000), round_trip=900, tbill=0.031, fee=0.02, rewards=0.08)


class Settings(Web):
    """The same pages with another T-bill yield, fee and, if given, reward rate."""

    def __init__(self, web, tbill, fee, rewards):
        super().__init__(market=json.loads(json.dumps(web.market)), trades=web.trades, bids=web.bids, asks=web.asks, rewards=web.rewards)
        if rewards:
            self.market["holdingRewardsEnabled"], self.rewards = True, REWARD_PAGE.replace("5%", f"{rewards:.0%}")
        self.market["feeSchedule"]["rate"], self.tbill = fee, tbill

    def __call__(self, url):
        if "BAMLH0A1HYBB" in url:
            return b"observation_date,BAMLH0A1HYBB\n2026-12-23,2.08\n"
        return f"observation_date,DGS1\n2026-12-22,{self.tbill * 100}\n".encode() if "DGS1" in url else super().__call__(url)


def run(folder, web, tbill=0.0474, fee=0.05, rewards=None, manual=Manual(), **changes):
    (folder / "config.yaml").write_text(CONFIG, encoding="utf-8")
    (folder / "registry.yaml").write_text(REGISTRY, encoding="utf-8")
    config = replace(pipeline.load_config(folder / "config.yaml"), **changes)
    raw = Raw(folder / f"raw{tbill}", NOW.date(), fetch=Settings(web, tbill, fee, rewards), clock=lambda: NOW)
    return pipeline.run(SLUG, config, load_registry(folder / "registry.yaml"), raw, {"southwest": manual})


@pytest.fixture(scope="module")
def recalculated(tmp_path_factory):
    """(Python result, key cells, every value Excel computed) for each story, untouched and with changed inputs."""
    folder = tmp_path_factory.mktemp("excel")
    jobs, expected = [], {}
    for n, (name, story) in enumerate(STORIES.items()):
        place = folder / str(n)
        place.mkdir()
        r = run(place, story["web"], manual=story.get("manual", Manual()))
        cells = excel.build(r, [Past.of(r), Past.of(r)], place / "book.xlsx")
        i, c = cells["inputs"], CHANGED
        pairs = [(i["base"], c["base"]), (i["tbill"], c["tbill"]), (i["fee"], c["fee"]), (i["round"], c["round_trip"]), (i["rewards"], c["rewards"])]
        pairs += [*zip(i["levels"], c["levels"]), *zip(i["ratios"], c["ratios"]), *zip(i["sizes"], c["sizes"])]
        changes = [{"sheet": ref.split("!")[0], "cell": ref.split("!")[1], "value": v} for ref, v in pairs]
        other = run(place, story["web"], tbill=c["tbill"], fee=c["fee"], rewards=c["rewards"], manual=story.get("manual", Manual()), base=c["base"], recoveries=c["levels"], sizes=c["sizes"],
                    round_trip=c["round_trip"], ratios={"filing": c["ratios"], "broad default": c["ratios"]})
        for label, result, change in (("as written", r, []), ("changed", other, changes)):
            expected[name, label] = (len(jobs), result, cells)
            jobs.append({"path": str(place / "book.xlsx"), "changes": change})
    (folder / "jobs.json").write_text(json.dumps(jobs), encoding="utf-8")
    for _ in range(2):
        done = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(Path(__file__).with_name("recalc.ps1")), "-Jobs", str(folder / "jobs.json"),
                        "-Out", str(folder / "out.json")], capture_output=True, text=True, errors="replace", timeout=300)
        if not any(code in done.stderr for code in EXCEL_DIED):
            break
    assert done.returncode == 0, done.stderr
    values = json.loads((folder / "out.json").read_text(encoding="utf-8"))
    return {key: (result, cells, values[n]) for key, (n, result, cells) in expected.items()}


@pytest.mark.parametrize("label", ["as written", "changed"])
@pytest.mark.parametrize("story", STORIES)
def test_excel_agrees_with_python(recalculated, story, label):
    r, cells, values = recalculated[story, label]
    assert [k for k, v in values.items() if v == "#ERROR"] == []
    at = lambda ref: values.get(ref.replace("$", ""))
    same = lambda ref, wanted, tolerance=1e-7: at(ref) == pytest.approx(wanted, abs=tolerance) if wanted is not None else not isinstance(at(ref), (int, float))
    odds = r.used.odds if r.used else {}
    for ref, level in zip([cells["credit"]["base"], *cells["credit"]["odds"]], [r.config.base, *r.config.recoveries]):
        assert same(ref, odds.get(level)), (ref, level)
    for side in r.sides:
        edge, depth = cells["edge"][side.name], cells["depth"][side.name]
        assert at(edge["verdict"]) == side.verdict.label
        base = odds.get(r.config.base)
        wins = base if side.name == "YES" or base is None else 1 - base
        assert same(edge["base"], None if base is None or not side.cost else wins / side.cost - r.growth)
        assert same(edge["limit"], side.limit)
        rewarded = side.with_rewards
        assert same(depth["reward"], side.reward)
        assert at(edge["verdict_with"]) == (rewarded.verdict.label if rewarded else "not known" if side.reward is None else side.verdict.label)
        assert same(edge["base_with"], rewarded.excess if rewarded else None if side.reward is None else side.excess.get((r.config.base, 1.0)))
        assert same(depth["capacity_with"], None if side.reward is None or not side.cost else rewarded.capacity if rewarded else side.capacity, 1e-4)
        assert same(depth["capacity"], side.capacity if side.cost else None, 1e-4)
        for k, level in enumerate(r.config.recoveries):
            for c, ratio in enumerate(r.ratios):
                assert same(edge["grid"][k][c], side.excess.get((level, ratio)))
        for ref, size in zip(depth["average"], r.config.sizes):
            assert same(ref, side.fills[size].average_cost)
        if side.cost:
            assert same(depth["loss"], side.round_trip.loss, 1e-4)


def test_the_unsettled_story_shows_both_values(recalculated):
    r, _, values = recalculated["sign not settled", "as written"]
    shown = [v for k, v in values.items() if k.startswith("Credit!") and isinstance(v, float)]
    for table in r.estimate.either:
        assert any(v == pytest.approx(table[0.4], abs=1e-7) for v in shown)


def test_the_sentences_excel_shows_carry_the_right_numbers(recalculated):
    _, cells, values = recalculated["reported spreads", "as written"]
    shown = {k: v.replace(",", ".") for k, v in values.items() if isinstance(v, str)}         # whatever the decimal separator of this computer
    assert shown["Summary!B5"] == "Polymarket: 10.0% bid. 10.8% ask. Credit: 1.68% at 40% recovery. grade B."
    assert "40% recovery. default odds 1.68%" in shown.values()
    assert {"x0.50", "x0.70", "x1.00"} <= set(shown.values())
    assert "Spent of $1000" in shown.values()


def test_company_totals(recalculated):
    r, cells, values = recalculated["reported spreads", "as written"]
    assert {k: values[ref] for k, ref in cells["company"].items()} == {
        "cash": 3.6e9, "debt_due": 2.153e9, "debt": 5.887e9, "cash_flow": 2.2e9, "capital_spending": 2.5e9, "free_cash_flow": -3e8}
    assert (r.company.cash, r.company.debt, r.company.free_cash_flow) == (3.6e9, 5.887e9, -3e8)
