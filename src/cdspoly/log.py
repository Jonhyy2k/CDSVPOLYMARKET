"""The daily log: one observation per confirmed market per US day, for testing whether Polymarket moves towards CDS."""
import hashlib
from functools import lru_cache
from pathlib import Path

from .http import SourceUnavailable
from .manual import load_manual
from .pipeline import Finished, Refused, check_entry, load_config, read_reports, run
from .registry import load_registry
from .sources.polymarket import EASTERN, MarketError
from .store import History

METHOD_FILES = ("terms.py", "pipeline.py", "model/*.py", "compare/*.py", "sources/*.py")


def method_id(home):
    """Changes whenever the code or settings behind the odds change, so that a break in the series can be told from a move in the market."""
    here = Path(__file__).parent
    found = hashlib.sha256((home / "config.yaml").read_bytes())
    for pattern in METHOD_FILES:
        for file in sorted(here.glob(pattern)):
            found.update(file.read_bytes().replace(b"\r\n", b"\n"))
    return found.hexdigest()[:12]


def _line(r):
    p = lambda x: "none" if x is None else f"{x:.1%}"
    odds = r.used and r.used.odds.get(r.config.base)
    return f"{p(r.book.best_bid):>6} / {p(r.book.best_ask):<6} " + (f"credit {odds:.2%}, grade {r.used.grade}" if odds is not None else "no credit odds")


def write_line(home, text):
    """The file to look at when nobody saw the run."""
    (home / "data").mkdir(exist_ok=True)
    with open(home / "data" / "log.txt", "a", encoding="utf-8", newline="\n") as file:
        file.write(text + "\n")


def log(home, raw, clock):
    """Log every confirmed market. Returns 0, or 1 if something needs a person."""
    registry, config = load_registry(home / "registry.yaml"), load_config(home / "config.yaml")
    manual = load_manual(home / "manual_inputs.yaml", {e.company.key for e in registry.values()})
    confirmed = {slug: e for slug, e in registry.items() if e.confirmed}
    if not confirmed:
        problem = "Nothing to log: no market in registry.yaml is confirmed. Run `python run.py confirm` once."
        print(problem)
        write_line(home, f"{clock():%Y-%m-%d %H:%M} UTC: {problem}")
        return 1
    started, history, method = clock(), History(home / "data" / "cdspoly.sqlite"), method_id(home)
    today = started.astimezone(EASTERN).date()
    done, remember = history.logged(today), lru_cache(read_reports)
    count, failures = dict.fromkeys(("logged", "already logged", "finished", "refused", "failed"), 0), []
    for slug, entry in confirmed.items():
        if slug in done:
            count["already logged"] += 1
            continue
        try:
            check_entry(entry, today)
            result = run(slug, config, registry, raw, manual, read_reports=remember, with_filings=False)
            outcome, note = ("logged" if history.save(result, logged_by=method) else "already logged"), _line(result)
        except Finished as reason:
            outcome, note = "finished", str(reason).splitlines()[0]
        except Refused as reason:
            outcome, note = "refused", str(reason).splitlines()[0]
        except Exception as problem:                # whatever went wrong here must not cost the other markets their day
            expected = isinstance(problem, (MarketError, SourceUnavailable))
            outcome, note = "failed", str(problem) if expected else f"unexpected {type(problem).__name__}: {problem}"
            failures.append(f"{slug}: {note}")
            history.log_failure(clock(), today, slug, note)
        count[outcome] += 1
        print(f"  {outcome:<15}{slug[:64]:<66}{note}", flush=True)
    waiting = len(registry) - len(confirmed)
    summary = ", ".join(f"{n} {what}" for what, n in count.items() if n or what == "logged") + (f", {waiting} not confirmed" if waiting else "")
    summary = f"{started:%Y-%m-%d %H:%M} UTC, US day {today}: {summary}. Days in the log: {history.days_logged()}. Method {method}"
    print(summary)
    write_line(home, "\n".join([summary, *(f"  {f}" for f in failures)]))
    return 1 if failures else 0
