"""Command line: cdspoly report <market address, slug or ID>. run.py in the project folder asks for the market instead."""
import argparse
import os
import sys
from datetime import date, datetime, timezone
from functools import partial
from pathlib import Path

from .http import SourceUnavailable, download, read_contact
from .llm.client import Claude
from .log import log, write_line
from .manual import ManualError, load_manual
from .pipeline import ConfigError, automatic, load_config, run
from .predict import predict
from .registry import RegistryError, load_registry
from .rebuild import rebuild
from .report import excel, html
from .report.text import render
from .sources.polymarket import MarketError
from .store import History, NotSaved, Past, Raw

HOME = Path(__file__).resolve().parents[2]
PROBLEMS = (MarketError, SourceUnavailable, NotSaved, RegistryError, ConfigError, ManualError)      # each has a message for a person


def safe_output():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # Windows consoles cannot print every character a question may hold
            stream.reconfigure(errors="replace")


def open_raw(home, day, offline, fetch, clock, once=False):
    return Raw(home / "data" / "raw", day, offline=offline, fetch=fetch or partial(download, contact=read_contact(home)), clock=clock, once=once)


def produce(reference, home, raw, decide=automatic, use_claude=True, **claude):
    """Make one report: print it, remember it, write its files. Returns the page, or None if the workbook could not be written.
    `claude` can hold another `key` or `connect`, for tests."""
    registry = load_registry(home / "registry.yaml")
    manual = load_manual(home / "manual_inputs.yaml", {e.company.key for e in registry.values()})
    config, history = load_config(home / "config.yaml"), History(home / "data" / "cdspoly.sqlite")
    asked = Claude(config.llm, history, **{"key": os.environ.get("ANTHROPIC_API_KEY")} | claude, offline=raw.offline, clock=raw.clock) if use_claude else None
    result = run(reference, config, registry, raw, manual, decide, claude=asked)
    if not raw.offline:                             # a rebuild is not a new observation
        history.save(result)
    print(render(result), end="")
    past = history.past(result.market.slug, before=result.market.source.retrieved_at) + [Past.of(result)]
    workbook = home / "reports" / result.asof.isoformat() / f"{result.market.slug}.xlsx"
    page = workbook.with_suffix(".html")
    html.build(result, page)
    try:
        excel.build(result, past, workbook)
    except PermissionError:
        print(f"Could not write {workbook}. Close it in Excel and run again.", file=sys.stderr)
        return None
    print(f"\nPage:     {page}\nWorkbook: {workbook}")
    if asked:
        print(f"Claude cost ${asked.spent:.4f}", file=sys.stderr)      # not part of the report, which a rebuild repeats word for word
    return page


def main(argv=None, home=HOME, fetch=None, clock=lambda: datetime.now(timezone.utc), **claude):
    parser = argparse.ArgumentParser(prog="cdspoly", description="Compares Polymarket bankruptcy and default odds with odds implied by CDS trades. Read-only.")
    commands = parser.add_subparsers(dest="command", required=True)
    report = commands.add_parser("report", help="report on one market")
    report.add_argument("market", help="market address, slug or ID")
    report.add_argument("--no-llm", action="store_true", help="do not ask Claude: keyword flags only, no facts from filings, no case for and against")
    report.add_argument("--offline", metavar="DATE", type=date.fromisoformat, help="rebuild from files saved on this UTC date, such as 2026-12-26")
    commands.add_parser("log", help="store today's quotes and odds for every confirmed market in registry.yaml; safe to run twice")
    commands.add_parser("rebuild", help="work out past gaps for every US market in registry.yaml from public history")
    commands.add_parser("predict", help="test on the rebuilt days whether the gap says where Polymarket goes next; no network")
    options = parser.parse_args(argv)

    safe_output()
    if options.command == "log":
        try:
            return log(home, open_raw(home, clock().date(), False, fetch, clock, once=True), clock)
        except PROBLEMS as problem:
            print(problem, file=sys.stderr)
            write_line(home, f"{clock():%Y-%m-%d %H:%M} UTC: {problem}")
            return 1
    if options.command == "rebuild":
        try:
            return rebuild(home, open_raw(home, clock().date(), False, fetch, clock, once=True), clock)
        except PROBLEMS as problem:
            print(problem, file=sys.stderr)
            return 1
    if options.command == "predict":
        return predict(home, clock)
    raw = open_raw(home, options.offline or clock().date(), options.offline is not None, fetch, clock)
    try:
        return 0 if produce(options.market, home, raw, use_claude=not options.no_llm, **claude) else 2
    except PROBLEMS as problem:
        print(problem, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
