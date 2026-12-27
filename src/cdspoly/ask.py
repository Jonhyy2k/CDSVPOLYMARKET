"""Asks for a market, shows which company it is about, and makes the report. Started by run.py."""
import re
import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from . import identify, registry
from .cli import HOME, PROBLEMS, open_raw, produce, safe_output
from .pipeline import Refused, sec_page, with_company
from .sources.polymarket import EASTERN, ChooseMarket
from .store import History

PAYS = {"filing": "a bankruptcy filing, or an announcement of one if the rules say so", "broad default": "any default: missed payments, debt swaps, bankruptcy, also at subsidiaries"}


def _card(market, entry, how, doubts, listed, found_as):
    c, names = entry.company, found_as(entry.company)
    rows = [("Market", market.question), ("Company", f"{c.name} ({f'CIK {c.cik}' if c.cik else 'not in the SEC list'})"), ("", how if not any(how in d for d in doubts) else ""),
            ("Pays on", PAYS[entry.kind]), ("Cut-off", f"{entry.cutoff:%d %b %Y}, US Eastern"),
            ("CDS trades", "reported under " + "; ".join(names[:4]) if names else "none under its name in the recent DTCC files, so the report will have no odds from CDS")]
    return "\n".join(["", *(f"  {label:<11}{text}" for label, text in rows if text), *(f"  {'Check' if n == 0 else '':<11}{d}" for n, d in enumerate(doubts))])


def _yes(read, question):
    while (answer := read(f"{question} (y/n) ").strip().lower()) not in ("y", "yes", "s", "sim", "n", "no", "não", "nao"):
        print("Please type y or n.")
    return answer[0] in "ys"


def _confirm(path, raw, read):
    """A `decide` for the pipeline: shows the match, takes a yes or another company, and writes the answer to registry.yaml."""
    def decide(market, proposal, found_as):
        entry, how, doubts = proposal.entry, proposal.how, proposal.doubts
        if entry.confirmed:
            return entry
        while True:
            print(_card(market, entry, how, doubts, proposal.listed, found_as))
            answer = read("\nIs this right? Type y, n, or the right company's ticker or CIK: ").strip()
            if answer.lower() in ("n", "no", "não", "nao"):
                raise Refused("Stopped. Nothing was saved.")
            if answer.lower() in ("y", "yes", "s", "sim"):
                break
            if not answer:
                continue
            match = identify.look_up(answer, sec_page(raw))
            if match is None:
                print(f"No company in the SEC's list has the ticker or CIK {answer}.")
            elif proposal.listed:
                raise Refused(f"{market.slug} is already in registry.yaml with another company. Change it there by hand.")
            else:
                entry, how, doubts = with_company(entry, match.company, registry.load_registry(path)), match.how, match.doubts
        if entry.company.us is None:
            entry = replace(entry, company=replace(entry.company, us=_yes(read, f"Is {entry.company.name} a US company?")))
        entry = replace(entry, confirmed=True)
        if entry.company.us:
            registry.save(path, market.slug, entry)
            print(f"Saved to registry.yaml as {entry.company.key}. You will not be asked about this market again.\n")
        return entry                                    # the pipeline refuses a company that is not American
    return decide


def _choose(options, read):
    print("\nThis event has several markets:")
    for n, (_, question) in enumerate(options, 1):
        print(f"  {n:>2}  {question}")
    while answer := read("\nWhich number? Press Enter to go back: ").strip():
        if answer.isdigit() and 1 <= int(answer) <= len(options):
            return options[int(answer) - 1][0]
        print(f"Please type a number from 1 to {len(options)}.")
    return None


def confirm_listed(home, read):
    """Shows every market in registry.yaml that waits for a yes, and confirms all of them but the ones left out."""
    path = home / "registry.yaml"
    waiting = [(slug, e) for slug, e in registry.load_registry(path).items() if not e.confirmed and e.company.us]
    if not waiting:
        print("Nothing left to confirm in registry.yaml.")
        return
    print("These markets in registry.yaml wait for your yes. Check the company, what the market pays on, and the cut-off:\n")
    for n, (slug, e) in enumerate(waiting, 1):
        print(f"  {n:>2}  {f'{e.company.name} (CIK {e.company.cik})':<44}{e.kind:<15}{e.cutoff:%d %b %Y}   {slug}")
    while answer := read("\nType y to confirm them all, the numbers that look wrong (such as 3 7) to confirm the rest, or Enter to change nothing: ").strip().lower():
        out = set() if answer in ("y", "yes", "s", "sim") else {int(n) for n in answer.replace(",", " ").split()} if re.fullmatch(r"[\d\s,]+", answer) else None
        if out is None or not out <= set(range(1, len(waiting) + 1)):
            print(f"Please type y, or numbers from 1 to {len(waiting)}.")
            continue
        for n, (slug, e) in enumerate(waiting, 1):
            if n not in out:
                registry.save(path, slug, replace(e, confirmed=True))
        print(f"Confirmed {len(waiting) - len(out)}." + (f" Left as they were: {', '.join(str(n) for n in sorted(out))}. Correct those in registry.yaml." if out else ""))
        return
    print("Nothing changed.")


def _one(text, home, read, fetch, clock, show_page, claude):
    raw = open_raw(home, clock().date(), False, fetch, clock)
    decide = _confirm(home / "registry.yaml", raw, read)
    print("Reading the market, the CDS trades and the filings. The first run of a day takes longer.")
    try:
        try:
            page = produce(text, home, raw, decide, **claude)
        except ChooseMarket as several:
            slug = _choose(several.options, read)
            page = slug and produce(slug, home, raw, decide, **claude)
    except PROBLEMS as problem:
        print(f"\n{problem}")
        return
    if page and _yes(read, "\nOpen the page now?"):
        show_page(page)


def log_state(home, now):
    """One line if the daily log has missed a whole US day."""
    last = History(home / "data" / "cdspoly.sqlite").last_logged()
    if last and last < now.astimezone(EASTERN).date() - timedelta(days=1):
        print(f"Note: the daily log last ran for {last:%d %b %Y}. See data/log.txt, or run it now with .venv\\Scripts\\cdspoly log\n")


def main(arguments, home=HOME, read=input, fetch=None, clock=lambda: datetime.now(timezone.utc), show_page=None, **claude):
    safe_output()
    if show_page is None:
        import webbrowser
        show_page = lambda page: webbrowser.open(page.as_uri())
    try:
        if arguments == ["confirm"]:
            confirm_listed(home, read)
            return 0
        log_state(home, clock())
        if arguments:
            _one(" ".join(arguments), home, read, fetch, clock, show_page, claude)
            return 0
        print("Compares a Polymarket bankruptcy or default market with credit markets. It only reads; it never trades.")
        while text := read("\nMarket address, ID or slug (Enter to stop): ").strip():
            _one(text, home, read, fetch, clock, show_page, claude)
    except (EOFError, KeyboardInterrupt):
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
