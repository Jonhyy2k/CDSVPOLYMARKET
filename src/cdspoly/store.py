"""Raw responses, saved before anything reads them so a report can be rebuilt offline, and the history of runs."""
import gzip
import json
import re
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from .http import SourceUnavailable, download
from .types import Source


class NotSaved(RuntimeError):
    pass


def _once(fetch):
    answers = {}

    def ask(url):
        if url not in answers:
            try:
                answers[url] = fetch(url)
            except SourceUnavailable as problem:
                answers[url] = problem
        if isinstance(answers[url], SourceUnavailable):
            raise answers[url]
        return answers[url]
    return ask


class Raw:
    """One run's window on the outside world. Files go to {root}/{day}/{source}/ with an index of what was fetched when."""

    def __init__(self, root, day, offline=False, fetch=download, clock=lambda: datetime.now(timezone.utc), once=False):
        """`once`: ask for each address a single time, and give the same answer or the same failure again."""
        self.root, self.day, self.offline, self.clock = Path(root), day.isoformat(), offline, clock
        self.fetch = _once(fetch) if once else fetch
        self._lock = threading.Lock()

    def _find(self, day, source, url):
        """Latest index entry for this address on that day. Pages that did not exist yet are recorded too."""
        index = self.root / day / source / "index.jsonl"
        if not index.exists():
            return None
        entries = [e for line in index.read_text(encoding="utf-8").splitlines() if (e := json.loads(line))["url"] == url]
        if not self.offline:
            entries = [e for e in entries if "file" in e]
        return max(entries, key=lambda e: e["retrieved_at"], default=None)

    def _read(self, day, source, entry):
        if "file" not in entry:
            raise SourceUnavailable(entry["error"], entry["status"])
        body = gzip.decompress((self.root / day / source / entry["file"]).read_bytes())
        return body, Source(source, entry["url"], datetime.fromisoformat(entry["retrieved_at"]))

    def _record(self, source, entry, body=None):
        folder = self.root / self.day / source
        with self._lock:
            folder.mkdir(parents=True, exist_ok=True)
            if body is not None:
                (folder / entry["file"]).write_bytes(gzip.compress(body))
            with open(folder / "index.jsonl", "a", encoding="utf-8") as index:
                index.write(json.dumps(entry) + "\n")

    def get(self, source, name, url, final=False, starts=b"", keep_failure=False):
        """Body and where it came from. `final` marks a file that never changes, which is then downloaded only once.

        `starts` is how real data begins. Anything else, such as a block page sent as a normal answer, is an error and is not kept.
        `keep_failure` records any failure, for pages a report can do without, so that a rebuild says the same.
        """
        if final and self.root.exists():
            days = sorted((p.name for p in self.root.iterdir() if p.name <= self.day), reverse=True)
        else:
            days = [self.day]
        if self.offline or final:
            for day in days:
                if entry := self._find(day, source, url):
                    return self._read(day, source, entry)
        if self.offline:
            raise NotSaved(f"no saved copy of {url} from {self.day}")
        now = self.clock()
        try:
            body = self.fetch(url)
        except SourceUnavailable as problem:
            if problem.status == 404 or keep_failure:
                self._record(source, {"url": url, "status": problem.status, "error": str(problem), "retrieved_at": now.isoformat()})
            raise
        if not body.lstrip().startswith(starts):
            raise SourceUnavailable(f"{urlsplit(url).hostname} did not return the expected data. It may be blocked on this network.")
        file = f"{re.sub(r'[^A-Za-z0-9._-]', '_', name)[:80]}.{now:%H%M%S}.gz"
        self._record(source, {"url": url, "file": file, "retrieved_at": now.isoformat()}, body)
        return body, Source(source, url, now)


# ---------- run history ----------
_TABLES = """
create table if not exists runs (id integer primary key, retrieved_at text, asof text, market_slug text);
create index if not exists runs_by_market on runs (market_slug, retrieved_at);
create table if not exists markets (run_id integer, condition_id text, question text, company text, kind text, cutoff text, api_end text, best_bid real,
    best_ask real, fee_rate real, tbill real, volume real);
create table if not exists books (run_id integer, side text, price real, shares real);
create table if not exists cds_trades (trade_id text primary key, company text, executed text, maturity text, coupon real, notional text, venue text,
    cash real, reported_spread real, spread_low real, spread_high real, settled_by text, rejected text, last_run integer);
create table if not exists credit_estimates (run_id integer, method text, grade text, used integer, base integer, recovery real, odds real, spread real, dated text,
    flags text, trade_ids text);
create table if not exists log (asof text, market_slug text, run_id integer, method text, primary key (asof, market_slug));
create table if not exists log_failures (time text, asof text, market_slug text, reason text);
create table if not exists rebuilt (asof text, market_slug text, company text, kind text, cutoff text, confirmed integer, market_day integer, mid real,
    mid_time text, last_trade real, last_trade_time text, trades_24h integer, odds real, odds_by_recovery text, spread real, grade text, dated text, flags text,
    trade_ids text, tbill real, dtcc_days_missing integer, missing text, method text, rebuilt_at text, primary key (asof, market_slug));
create table if not exists llm_calls (id integer primary key, key text, time text, market_slug text, task text, model text, input_tokens integer,
    output_tokens integer, cost real, stop_reason text, output text, accepted integer, problem text);
create index if not exists llm_calls_by_key on llm_calls (key);
create table if not exists rewards (run_id integer, side text, pays integer, rate real, reward real, excess real, capacity real, verdict text, reason text);
create table if not exists comparisons (run_id integer, side text, cost real, limit_odds real, excess real, capacity real, verdict text, reason text);
"""


@dataclass(frozen=True)
class Past:
    """One earlier run of a market. Odds and spread are at the base recovery."""
    time: datetime
    bid: float | None
    ask: float | None
    method: str | None
    grade: str | None
    odds: float | None
    spread: float | None
    no: str
    yes: str

    @classmethod
    def of(cls, r):
        """This run, in the same shape."""
        m, (no, yes) = r.used, r.sides
        return cls(r.market.source.retrieved_at, r.book.best_bid, r.book.best_ask, m and m.name, m and m.grade, m.odds.get(r.config.base) if m else None, m and m.spread,
                   no.verdict.label, yes.verdict.label)


class History:
    def __init__(self, path):
        self.path = Path(path)

    @contextmanager
    def _open(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path)
        try:
            with db:                                # commits, or rolls back if anything fails
                db.executescript(_TABLES)
                yield db
        finally:
            db.close()

    def save(self, r, logged_by=None):
        """Store one live run. Trades are kept once each, in their latest state.

        `logged_by` names the method when this is the day's observation for the log. A market has one a day: if it is already there, nothing is stored
        and the answer is False.
        """
        put = lambda db, table, *rows: db.executemany(f"insert or replace into {table} values ({','.join('?' * len(rows[0]))})", rows) if rows else None
        m, base = r.market, r.config.base
        with self._open() as db:
            if logged_by and not db.execute("insert or ignore into log values (?, ?, null, ?)", (r.asof.isoformat(), m.slug, logged_by)).rowcount:
                return False
            run = db.execute("insert into runs (retrieved_at, asof, market_slug) values (?, ?, ?)", (m.source.retrieved_at.isoformat(), r.asof.isoformat(), m.slug)).lastrowid
            put(db, "markets", (run, m.condition_id, m.question, r.entry.company.key, r.entry.kind, r.entry.cutoff.isoformat(), m.api_end.isoformat(),
                                r.book.best_bid, r.book.best_ask, m.fee_rate, r.tbill, m.volume))
            put(db, "books", *[(run, side, price, shares) for side, levels in (("bid", r.book.bids), ("ask", r.book.asks)) for price, shares in levels])
            put(db, "cds_trades", *[
                (t.id, r.entry.company.key, t.executed.isoformat(), t.maturity and t.maturity.isoformat(), t.coupon, t.notional, t.venue, t.cash, t.reported_spread,
                 t.spreads[0] if t.spreads else None, t.spreads[-1] if t.spreads else None, t.settled_by, t.rejected, run) for t in r.trades])
            ids = json.dumps([t.id for t in r.estimate.selection.trades])
            put(db, "credit_estimates", *[
                (run, method.name, method.grade, int(method is r.used), int(level == base), level, method.odds.get(level), method.spread, method.dated.isoformat(), ",".join(method.flags),
                 ids if method.name == "CDS trades" else None) for method in r.methods for level in sorted({base, *r.config.recoveries})])
            put(db, "comparisons", *[(run, s.name, s.cost, s.limit, s.excess.get((base, 1.0)), s.capacity, s.verdict.label, s.verdict.reason) for s in r.sides])
            put(db, "rewards", *[(run, s.name, r.rewards.pays, r.rewards.rate, s.reward, *((w.excess, w.capacity, w.verdict.label, w.verdict.reason) if (w := s.with_rewards) else (None,) * 4))
                                 for s in r.sides])
            if logged_by:
                db.execute("update log set run_id = ? where asof = ? and market_slug = ?", (run, r.asof.isoformat(), m.slug))
        return True

    def logged(self, asof):
        """Markets that already have their observation for this US day."""
        with self._open() as db:
            return {slug for slug, in db.execute("select market_slug from log where asof = ?", (asof.isoformat(),))}

    def last_logged(self):
        """The latest US day in the log, or None."""
        if not self.path.exists():
            return None
        with self._open() as db:
            day, = db.execute("select max(asof) from log").fetchone()
        return day and date.fromisoformat(day)

    def days_logged(self):
        with self._open() as db:
            return db.execute("select count(distinct asof) from log").fetchone()[0]

    def log_failure(self, time, asof, slug, reason):
        with self._open() as db:
            db.execute("insert into log_failures values (?, ?, ?, ?)", (time.isoformat(), asof.isoformat(), slug, reason))

    def save_call(self, **call):
        """One answer from Claude, as it came, with what it cost and what was wrong with it."""
        with self._open() as db:
            db.execute(f"insert into llm_calls ({','.join(call)}) values ({','.join(':' + n for n in call)})", call)

    def find_answer(self, key):
        """(text, time) of the latest accepted answer to exactly this question, or None."""
        if not self.path.exists():
            return None
        with self._open() as db:
            found = db.execute("select output, time from llm_calls where key = ? and accepted order by id desc limit 1", (key,)).fetchone()
        return found and (found[0], datetime.fromisoformat(found[1]))

    def save_rebuilt(self, rows):
        """Past days worked out from public history. Kept apart from what was seen live. Replaces what was rebuilt before for the same markets."""
        with self._open() as db:
            db.executemany("delete from rebuilt where market_slug = ?", [(slug,) for slug in {r["market_slug"] for r in rows}])
            names = list(rows[0])
            db.executemany(f"insert into rebuilt ({','.join(names)}) values ({','.join(':' + n for n in names)})", rows)

    def rebuilt(self):
        """Every rebuilt market-day, oldest first."""
        if not self.path.exists():
            return []
        with self._open() as db:
            found = db.execute("select * from rebuilt order by asof, market_slug")
            names = [c[0] for c in found.description]
            return [dict(zip(names, values)) for values in found]

    def past(self, slug, before):
        """Earlier runs of one market, oldest first."""
        if not self.path.exists():
            return []
        with self._open() as db:
            found = db.execute("""
                select r.retrieved_at, m.best_bid, m.best_ask, e.method, e.grade, e.odds, e.spread, no.verdict, yes.verdict
                from runs r join markets m on m.run_id = r.id
                join comparisons no on no.run_id = r.id and no.side = 'NO' join comparisons yes on yes.run_id = r.id and yes.side = 'YES'
                left join credit_estimates e on e.run_id = r.id and e.used = 1 and e.base = 1
                where r.market_slug = ? and r.retrieved_at < ? order by r.retrieved_at""", (slug, before.isoformat())).fetchall()
        return [Past(datetime.fromisoformat(time), *rest) for time, *rest in found]
