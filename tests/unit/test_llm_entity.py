"""Finding a company the rules name loosely: code picks the candidates, Claude picks one of them or none, a person confirms."""
import json

import pytest
from fake_claude import KEY, Server
from test_identify import TICKERS, record

from cdspoly import identify
from cdspoly.llm import entity
from cdspoly.llm.client import Claude, Settings, Unavailable
from cdspoly.store import History

LISTED = list(json.loads(TICKERS).values())


@pytest.fixture
def ask(tmp_path):
    def run(name, *answers):
        server = Server(*answers)
        claude = Claude(Settings("h", "s", 0.10, 100_000, {"h": (0.1, 0.5), "s": (2.0, 10.0)}), History(tmp_path / "db"), KEY, connect=server.connect)
        return server, entity.match(claude, *name, identify.named(*name), lambda n, url: TICKERS if "company_tickers" in url else record())
    return run


SOUTHWEST = ("Will Southwest file for bankruptcy before June?", 'This market will resolve to "Yes" if Southwest files for bankruptcy.')


def test_candidates_share_a_word_with_the_name_and_are_at_most_ten():
    found = entity.candidates(["Southwest"], LISTED)
    assert [c["title"] for c in found] == ["SOUTHWEST AIRLINES CO"]
    assert len(entity.candidates(["Acme"], [dict(cik_str=n, ticker=f"A{n}", title=f"Acme {n} Corp") for n in range(50)])) == 10


def test_common_words_do_not_make_a_candidate():
    assert entity.candidates(["Penney Holdings LLC"], LISTED) == []


def test_a_chosen_company_is_still_a_doubt_for_a_person(ask):
    server, match = ask(SOUTHWEST, {"id": "92380"})
    assert match.company.cik == 92380 and "Claude" in match.how
    assert any("Claude" in d for d in match.doubts)
    sent = server.asked[0]["messages"][0]["content"]
    assert "SOUTHWEST AIRLINES CO" in sent and SOUTHWEST[0] in sent and "if Southwest files for bankruptcy" in sent       # its trade can only be told from the market's own words


def test_none_leaves_the_match_as_it_was(ask):
    assert ask(SOUTHWEST, {"id": "none"})[1] is None


def test_an_id_that_was_not_offered_is_never_accepted(ask):
    with pytest.raises(Unavailable, match="failed the checks"):
        ask(SOUTHWEST, *[{"id": "1874178"}] * 3)


def test_without_candidates_nothing_is_asked(ask):
    server, match = ask(("Will Acme file for bankruptcy before June?", "It must file."))
    assert match is None and server.asked == []


def test_a_legal_form_alone_makes_no_candidate():
    assert entity.candidates(["Norwegian Air Shuttle ASA"], [dict(cik_str=1, ticker="EQNR", title="EQUINOR ASA")]) == []
