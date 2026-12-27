"""The labelled contracts are complete, and the score counts what it says it counts."""
from cdspoly.llm.checks import find_quote
from cdspoly.llm.contract import EVENTS, Contract
from score import accepted, api_end, grade, load, load_names

CASES = load()


def right(case):
    """An answer that agrees with the labels, using the first accepted one everywhere."""
    first = lambda v: v[0] if isinstance(v, list) else v
    if first(case["kind"]) == "neither":
        return Contract.model_validate(dict(kind="neither", company="", deadline="", later=dict(answer="no", quote=""), events={n: dict(answer="unclear", quote="") for n in EVENTS}, doubts=[]))
    later = first(case["later"])
    written = lambda day: f"{day:%B} {day.day}, {day.year}"
    from datetime import date
    return Contract.model_validate(dict(kind=first(case["kind"]), company=case["company"][0], deadline=written(date.fromisoformat(case["deadline"])),
                                        later=dict(answer="no", quote="") if later == "none" else dict(answer="yes", quote=written(date.fromisoformat(later))),
                                        events={n: dict(answer=first(case["events"][n]), quote="x") for n in EVENTS}, doubts=[]))


def test_there_are_25_different_contracts_each_fully_labelled():
    assert len({c["slug"] for c in CASES}) == 25
    for c in CASES:
        assert c["rules"].strip() and set(c.get("events", EVENTS)) == set(EVENTS), c["slug"]
        assert all(a in ("counts", "does not count", "unclear") for v in c.get("events", {}).values() for a in accepted(v))


def test_the_labelled_companies_are_named_in_the_rules():
    for c in CASES:
        assert all(find_quote(name, c["question"] + "\n" + c["rules"]) for name in c.get("company", [])), c["slug"]


def test_a_perfect_answer_scores_everything():
    fields = [f for c in CASES for f in grade(c, right(c))]
    assert len(fields) == 23 * 16 + 2 and all(f.right for f in fields)


def test_each_wrong_field_is_counted_once():
    case = next(c for c in CASES if "southwest" in c["slug"])
    answer = right(case)
    answer.events.receiver.answer, answer.later.answer, answer.company = "counts", "no", "Southwest"
    assert {f.name for f in grade(case, answer) if not f.right} == {"receiver", "later", "company"}


def test_no_answer_is_all_wrong():
    case = CASES[0]
    assert len(grade(case, None)) == 16 and not any(f.right for f in grade(case, None))


def test_polymarkets_end_date_is_read_in_eastern_time():
    assert str(api_end(next(c for c in CASES if "xerox" in c["slug"]))) == "2026-12-31"


def test_the_extra_company_names_hold_both_kinds():
    ciks = [n["cik"] for n in load_names()]
    assert len(ciks) >= 12 and "none" in ciks and any(isinstance(c, int) for c in ciks)


def test_the_page_for_checking_shows_every_contract_and_its_rules():
    from check import page
    text = page(CASES)
    assert text.count("<details open") == 25 and "<script" not in text
    assert all(c["rules"][:40].replace('"', "&quot;").split("&")[0][:25] in text for c in CASES)


def test_measuring_counts_a_missing_answer_as_wrong(capsys):
    from measure import report
    share, wrong = report([(CASES[0], None, "no answer", 0.0)], [("Celsius", "none", 1341766, "Claude", False, 0.0), ("Credit Suisse", "none", 1053092, "code", False, 0.0), ("Rivian", 1874178, "none", "Claude", False, 0.0)])
    assert (share, wrong) == (0.0, 1)
    out = capsys.readouterr().out
    assert "WRONG" in out and out.count("a person is asked") == 2


def test_fields_with_one_accepted_answer_are_also_scored_alone(capsys):
    """Where two answers are accepted the score is easier, so it must not hide a poor one."""
    from measure import report
    from types import SimpleNamespace
    case = next(c for c in CASES if "wework" in c["slug"])
    answer = right(case)
    answer.events.missed_payment.answer = "counts"
    two = sum(isinstance(v, list) and len(v) > 1 for v in [case["kind"], case["company"], case["later"], *case["events"].values()])
    share, _ = report([(case, SimpleNamespace(value=answer, model="m"), None, 0.0)], [])
    assert share == 15 / 16 and two > 0
    assert f"With one accepted answer: {15 - two} of {16 - two}" in capsys.readouterr().out


def test_the_measurement_runs_from_end_to_end(tmp_path, capsys):
    """Claude and the SEC are replaced, so a real run cannot stop half-way on a mistake in the script."""
    import json
    from fake_claude import KEY, Scripted
    from measure import pick_companies, read_contracts, report
    from cdspoly.cli import HOME
    from cdspoly.llm.client import Claude
    from cdspoly.pipeline import load_config
    from cdspoly.store import History
    listed = {str(n): dict(cik_str=cik, ticker=f"T{n}", title=title) for n, (cik, title) in enumerate([(1639825, "PELOTON INTERACTIVE, INC."), (1341766, "Celsius Holdings, Inc."), (1874178, "Rivian Automotive, Inc. / DE")])}
    get = lambda name, url: json.dumps(listed if "company_tickers" in url else {"stateOfIncorporation": "DE"}).encode()
    server, settings = Scripted(contract=right(CASES[0]).model_dump() | {"company": "nobody"}, entity={"id": "none"}), load_config(HOME / "config.yaml").llm
    make = lambda slug: Claude(settings, History(tmp_path / "eval.sqlite"), key=KEY, connect=server.connect, market=slug)
    contracts, companies = read_contracts(CASES[:3], make), pick_companies(CASES, get, make)
    assert len(contracts) == 3 and all(answer is None and why for _, answer, why, _ in contracts)       # an answer that fails the checks counts as no answer
    assert len(companies) == 23 + len(load_names()) and server.tasks.count("entity") > 0
    assert report(contracts, companies)[0] == 0
    assert KEY not in capsys.readouterr().out
