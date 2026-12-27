import http.server
import threading
from datetime import date, datetime, timezone

import pytest

from cdspoly.http import SourceUnavailable, download
from cdspoly.registry import Entry, RegistryError, load_registry, save
from cdspoly.sources.rates import latest_yield
from cdspoly.store import NotSaved, Raw
from cdspoly.types import Company

NOW = datetime(2026, 12, 26, 22, 0, tzinfo=timezone.utc)
CSV = b"observation_date,DGS1\n2026-12-21,4.76\n2026-12-22,4.74\n2026-12-25,\n2026-12-26,.\n"


def test_latest_yield_skips_days_without_a_value():
    assert latest_yield(CSV, asof=date(2026, 12, 26)) == (0.0474, date(2026, 12, 22))


def test_yield_never_comes_from_after_the_report_date():
    assert latest_yield(CSV, asof=date(2026, 12, 21)) == (0.0476, date(2026, 12, 21))


DAY = NOW.date()


def online(folder, body=b"live answer", day=DAY, at=NOW):
    return Raw(folder, day, fetch=lambda url: body, clock=lambda: at)


def offline(folder, day=DAY):
    return Raw(folder, day, offline=True, fetch=lambda url: pytest.fail("used the network"))


def test_a_saved_response_can_be_read_back_offline(tmp_path):
    online(tmp_path).get("fred", "DGS1.csv", "https://x/DGS1")
    body, source = offline(tmp_path).get("fred", "DGS1.csv", "https://x/DGS1")
    assert (body, source.retrieved_at, source.url) == (b"live answer", NOW, "https://x/DGS1")


def test_offline_uses_the_latest_copy_of_the_day(tmp_path):
    online(tmp_path, b"first").get("clob", "book", "https://x/book")
    online(tmp_path, b"second", at=NOW.replace(hour=23)).get("clob", "book", "https://x/book")
    assert offline(tmp_path).get("clob", "book", "https://x/book")[0] == b"second"


def test_offline_without_a_saved_copy_says_so(tmp_path):
    with pytest.raises(NotSaved):
        offline(tmp_path).get("fred", "DGS1.csv", "https://x/DGS1")


def test_a_finished_daily_file_is_downloaded_once(tmp_path):
    online(tmp_path, b"PK").get("dtcc", "a.zip", "https://x/a.zip", final=True)
    later = Raw(tmp_path, date(2026, 12, 27), fetch=lambda url: pytest.fail("downloaded twice"))
    assert later.get("dtcc", "a.zip", "https://x/a.zip", final=True)[0] == b"PK"


def test_a_rebuild_ignores_files_that_were_fetched_after_that_day(tmp_path):
    online(tmp_path, b"PK", day=date(2026, 12, 27)).get("dtcc", "a.zip", "https://x/a.zip", final=True)
    with pytest.raises(NotSaved):
        offline(tmp_path, DAY).get("dtcc", "a.zip", "https://x/a.zip", final=True)


def test_requests_do_not_pose_as_a_browser():
    # FRED leaves requests that claim to be a browser hanging until they time out
    class Echo(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(self.headers["User-Agent"].encode())

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Echo)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert download(f"http://127.0.0.1:{server.server_port}/") == b"python-http-client/1.0"
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("status", [403, 451, 500])
def test_a_refused_request_names_the_site_and_the_status(status):
    class Refuse(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(status)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Refuse)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with pytest.raises(SourceUnavailable) as problem:
            download(f"http://127.0.0.1:{server.server_port}/book")
    finally:
        server.shutdown()
        server.server_close()
    assert "127.0.0.1" in str(problem.value) and str(status) in str(problem.value)
    assert problem.value.status == status


REGISTRY = """
companies:
  southwest: {name: Southwest Airlines, cik: 92380, us: true, red6: 8C8BB5, dtcc_names: ['\\bSOUTHWEST AIR']}
markets:
  will-southwest-file: {company: southwest, kind: filing, cutoff: 2027-12-31, confirmed: false}
"""


def registry(tmp_path, text):
    path = tmp_path / "registry.yaml"
    path.write_text(text, encoding="utf-8")
    return load_registry(path)


def test_registry_links_a_market_to_its_company(tmp_path):
    entry = registry(tmp_path, REGISTRY)["will-southwest-file"]
    assert (entry.company.name, entry.kind, entry.cutoff, entry.confirmed) == ("Southwest Airlines", "filing", date(2027, 12, 31), False)


@pytest.mark.parametrize("old, new", [("company: southwest", "company: southwst"), ("kind: filing", "kind: filling"), ("cutoff: 2027-12-31", "cutoff: soon")])
def test_a_mistake_in_the_registry_is_an_error_not_a_guess(tmp_path, old, new):
    with pytest.raises(RegistryError):
        registry(tmp_path, REGISTRY.replace(old, new))


# ---------- saving a confirmed match ----------
SAVED = """# João's notes stay
companies:
  delta: {name: Delta Air Lines, cik: 27904, us: true, red6: 26BA97, dtcc_names: ['\\bDELTA AIR ?LINES\\b']}   # checked

markets:
  # Airlines
  will-delta-file: {company: delta, kind: filing, cutoff: 2027-12-31, confirmed: false}   # end 2027
"""
RIVIAN = Company(key="rivian", name="Rivian Automotive", cik=1874178, us=True, names=("Rivian Automotive, Inc.",))


def saved(tmp_path, slug, entry, text=SAVED):
    path = tmp_path / "registry.yaml"
    path.write_bytes(text.encode())
    save(path, slug, entry)
    return path.read_bytes().decode(), load_registry(path)


def test_a_new_company_and_market_are_added_and_every_other_line_stays(tmp_path):
    entry = Entry(RIVIAN, "filing", date(2026, 12, 31), True)
    text, entries = saved(tmp_path, "will-rivian-file", entry)
    assert entries["will-rivian-file"] == entry
    assert [l for l in SAVED.splitlines() if l not in text.splitlines()] == []
    assert entries["will-delta-file"].confirmed is False


def test_a_second_market_reuses_the_company(tmp_path):
    first, _ = saved(tmp_path, "a", Entry(RIVIAN, "filing", date(2026, 12, 31), True))
    text, entries = saved(tmp_path, "b", Entry(RIVIAN, "filing", date(2027, 12, 31), True), first)
    assert text.count("1874178") == 1
    assert entries["b"].company == entries["a"].company


def test_confirming_a_listed_market_changes_only_that_word(tmp_path):
    listed = load_from(tmp_path)["will-delta-file"]
    text, entries = saved(tmp_path, "will-delta-file", Entry(listed.company, listed.kind, listed.cutoff, True))
    assert text == SAVED.replace("confirmed: false", "confirmed: true")
    assert entries["will-delta-file"].confirmed


def load_from(tmp_path, text=SAVED):
    path = tmp_path / "registry.yaml"
    path.write_bytes(text.encode())
    return load_registry(path)


def test_a_name_cannot_add_anything_else_to_the_file(tmp_path):
    odd = Company(key="x", name='X", us: false}\n  evil: {name: "Y', cik=None, us=True, names=("X: # {}",))
    _, entries = saved(tmp_path, "x: {", Entry(odd, "filing", date(2026, 12, 31), True))
    assert entries["x: {"].company == odd
    assert len(entries) == 2


def test_windows_line_endings_are_kept(tmp_path):
    text, _ = saved(tmp_path, "a", Entry(RIVIAN, "filing", date(2026, 12, 31), True), SAVED.replace("\n", "\r\n"))
    assert "\n" not in text.replace("\r\n", "")


def test_a_different_company_under_a_used_key_is_refused_and_nothing_changes(tmp_path):
    path = tmp_path / "registry.yaml"
    load_from(tmp_path)
    with pytest.raises(RegistryError):
        save(path, "will-delta-file", Entry(RIVIAN, "filing", date(2026, 12, 31), True))
    assert path.read_bytes().decode() == SAVED


@pytest.mark.parametrize("company", ["{name: X, cik: 1, us: true}", "{name: X, cik: 1, us: maybe, names: [X]}"])
def test_a_company_needs_a_cds_name_and_a_clear_country(tmp_path, company):
    with pytest.raises(RegistryError):
        load_from(tmp_path, f"companies:\n  x: {company}\nmarkets:\n  m: {{company: x, kind: filing, cutoff: 2027-12-31}}\n")


@pytest.mark.parametrize("name", ["registry.yaml", "config.yaml", "manual_inputs.yaml"])
def test_a_typing_mistake_in_a_settings_file_is_explained(report, home, name):
    (home / name).write_text("a: [1, 2", encoding="utf-8")
    code, _, problem = report()
    assert code == 2 and name in problem and "line" in problem
