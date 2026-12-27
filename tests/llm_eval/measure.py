"""How well Claude reads the 25 labelled contracts and picks companies. Costs a few cents.

.venv\\Scripts\\python tests\\llm_eval\\measure.py [--model claude-sonnet-5-6]
"""
import argparse
import json
import os
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from cdspoly import identify
from cdspoly.cli import HOME, open_raw, safe_output
from cdspoly.llm import contract, entity
from cdspoly.llm.client import Claude, Unavailable
from cdspoly.pipeline import load_config, sec_page
from cdspoly.store import History

sys.path.insert(0, str(Path(__file__).parent))
from score import accepted, api_end, grade, load, load_names

AT_ONCE = 6


def read_contracts(cases, make):
    def one(case):
        claude = make(case["slug"])
        try:
            answer = contract.read(claude, case["question"], case["rules"], api_end(case))
        except Unavailable as problem:
            return case, None, str(problem), claude.spent
        return case, answer, None, claude.spent
    with ThreadPoolExecutor(AT_ONCE) as pool:
        return list(pool.map(one, cases))


def pick_companies(cases, get, make):
    """(name, wanted, what the tool offers, by whom, accepted without a person?)"""
    asked = [(c["question"], c["rules"], c["cik"]) for c in cases if "events" in c]
    asked += [(f"Will {n['name']} file for bankruptcy by June 30, 2027?", f'This market will resolve to "Yes" if {n["name"]}, {n["what"]}, files for bankruptcy by June 30, 2027.', n["cik"]) for n in load_names()]

    def one(x):
        question, rules, wanted = x
        name, claude = identify.named(question, rules), make("names")
        match, by = identify.match(name, get), "code"
        if match.company.cik is None:
            try:
                match, by = entity.match(claude, question, rules, name, get) or match, "Claude"
            except Unavailable as problem:
                by = f"Claude, {problem}"
        return name.short, wanted, match.company.cik or "none", by, not match.doubts, claude.spent
    with ThreadPoolExecutor(AT_ONCE) as pool:
        return list(pool.map(one, asked))


def report(contracts, companies):
    fields = [(case, f) for case, answer, _, _ in contracts for f in grade(case, answer and answer.value)]
    right, by_field = sum(f.right for _, f in fields), {}
    for _, f in fields:
        by_field.setdefault(f.name, []).append(f.right)
    print(f"CONTRACT TERMS: {right} of {len(fields)} fields right, {right / len(fields):.1%}. Target 95%")
    single = [f.right for _, f in fields if len(f.wanted) == 1]
    print(f"With one accepted answer: {sum(single)} of {len(single)}, {sum(single) / max(1, len(single)):.1%}\n")
    for name, results in by_field.items():
        print(f"  {name:<20}{sum(results):>3} of {len(results)}")
    print("\nWrong:")
    for case, f in fields:
        if not f.right:
            print(f"  {case['slug'][:44]:<46}{f.name:<19}wanted {' or '.join(map(str, f.wanted))}, got {f.got}")
    print("\nWho answered: " + ", ".join(f"{model} {n}" for model, n in Counter(a.model if a else f"nobody ({why})" for _, a, why, _ in contracts).items()))
    print(f"Cost: ${sum(c for *_, c in contracts):.4f}, ${sum(c for *_, c in contracts) / len(contracts):.4f} a contract\n")
    wrong = [c for c in companies if c[2] != c[1] and c[2] != "none" and (c[4] or c[3] == "Claude")]
    print(f"COMPANIES: {len(companies)}, wrong ones accepted or picked by Claude: {len(wrong)}. Target 0")
    for name, wanted, got, by, sure, _ in companies:
        note = "right" if got == wanted else "missed, so a person is asked" if got == "none" else "WRONG" if sure or by == "Claude" else "doubtful, so a person is asked"
        print(f"  {str(name):<24}wanted {wanted!s:<10}got {got!s:<10}{by:<8}{note}")
    return right / len(fields), len(wrong)


def main(argv=None, **claude):
    parser = argparse.ArgumentParser()
    parser.add_argument("--model")
    options = parser.parse_args(argv)
    safe_output()
    now = datetime.now(timezone.utc)
    settings = load_config(HOME / "config.yaml").llm
    settings = replace(settings, model=options.model or settings.model)
    history = History(HOME / "data" / "llm_eval.sqlite")
    make = lambda slug: Claude(settings, history, **{"key": os.environ.get("ANTHROPIC_API_KEY")} | claude, market=slug)
    raw, cases = open_raw(HOME, now.date(), False, None, lambda: now, once=True), load()
    get = sec_page(raw)
    identify.listed(get)                            # fetched once, before the threads start
    contracts, companies = read_contracts(cases, make), pick_companies(cases, get, make)
    share, wrong = report(contracts, companies)
    folder = HOME / "data" / "llm_eval"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{now:%Y-%m-%d_%H%M%S}_{settings.model}.json").write_text(json.dumps(dict(share=share, wrong_companies=wrong, answers={
        case["slug"]: answer and answer.value.model_dump() for case, answer, *_ in contracts}), indent=1, ensure_ascii=False), encoding="utf-8")
    return 0 if share >= 0.95 and not wrong else 1


if __name__ == "__main__":
    sys.exit(main())
