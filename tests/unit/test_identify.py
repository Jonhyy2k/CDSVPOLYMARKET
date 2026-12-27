"""Which company a market is about. Rule texts are shortened from markets read on 27 December 2026."""
import json

import pytest

from cdspoly import identify, names

RIVIAN = ('This market will resolve to "Yes" if Rivian announces that it will file for bankruptcy by December 31, 2026, 11:59 PM ET.\n\n"Rivian" refers to '
          "Rivian Automotive, Inc. (Nasdaq: RIVN), the parent company of the Rivian group, its operating subsidiary Rivian Automotive, LLC, or any other entity.")
STRATEGY = '"MicroStrategy" refers to Strategy Inc (formerly MicroStrategy Incorporated; Nasdaq: MSTR), the parent company of the Strategy group, or any other entity.'
JETBLUE = '"JetBlue Airways" (or "JetBlue") refers to JetBlue Airways Corporation (Nasdaq: JBLU), the parent company of the JetBlue group.'
UNITED = "United refers to United Airlines Holdings, Inc. (Nasdaq: UAL), its airline subsidiary United Airlines, Inc., and any other entity controlled by it."
RYANAIR = "Ryanair refers to Ryanair Holdings plc (Euronext Dublin: RYA; Nasdaq: RYAAY), its main airline subsidiary Ryanair DAC, and any other entity."
WIZZ = "Wizz Air refers to Wizz Air Holdings Plc (LSE: WIZZ), its airline subsidiaries Wizz Air Hungary Zrt. (Wizz Air Hungary Ltd.) and others."
OPENAI = '"OpenAI" refers to OpenAI Group PBC, the company that holds the OpenAI business and is controlled by the OpenAI Foundation.'
SHAW = "“D. E. Shaw”: D. E. Shaw & Co., L.P., or its successor by name change, reincorporation, conversion to another entity type or new holding company."
APPLIED = '"Applied Digital": Applied Digital Corporation, or its successor by name change, reincorporation or new holding company, but not any other company.'
IREN = '"IREN": IREN Limited, or its successor by name change, but not any other company.'


@pytest.mark.parametrize("question, rules, legal, tickers", [
    ("Will Rivian announce bankruptcy before 2027?", RIVIAN, "Rivian Automotive, Inc.", ("RIVN",)),
    ("Will MicroStrategy announce bankruptcy before 2027?", STRATEGY, "Strategy Inc", ("MSTR",)),
    ("Will JetBlue Airways announce bankruptcy before 2027?", JETBLUE, "JetBlue Airways Corporation", ("JBLU",)),
    ("Will United Airlines file for bankruptcy by December 31, 2027?", UNITED, "United Airlines Holdings, Inc.", ("UAL",)),
    ("Will Ryanair file for bankruptcy by December 31, 2027?", RYANAIR, "Ryanair Holdings plc", ("RYAAY",)),
    ("Will Wizz Air file for bankruptcy by December 31, 2027?", WIZZ, "Wizz Air Holdings Plc", ()),
    ("Will OpenAI announce bankruptcy before 2027?", OPENAI, "OpenAI Group PBC", ()),
    ("Will D. E. Shaw default before 2028?", SHAW, "D. E. Shaw & Co., L.P.", ()),
    ("Will Applied Digital default before 2028?", APPLIED, "Applied Digital Corporation", ())])
def test_the_rules_name_the_legal_company_and_its_us_ticker(question, rules, legal, tickers):
    named = identify.named(question, rules)
    assert (named.legal, named.tickers) == (legal, tickers)


@pytest.mark.parametrize("question, short", [
    ("Will Hertz file for bankruptcy by June 30, 2027?", "Hertz"), ("Will Wildberries announce bankruptcy before 2027?", "Wildberries"),
    ("Will Saks file Chapter 11 Bankruptcy by January 31?", "Saks"), ("Will Vanke default on debt by December 31?", "Vanke"), ("Tether Insolvent in 2024?", "Tether"),
    ("Will Cluely declare bankruptcy in 2025?", "Cluely")])
def test_without_a_definition_only_the_name_in_the_question_is_known(question, short):
    named = identify.named(question, "Resolves to Yes if it files for bankruptcy.")
    assert (named.short, named.legal) == (short, None)


def test_a_definition_of_some_other_company_is_not_used():
    assert identify.named("Will Hertz file for bankruptcy by June 30, 2027?", '"Avis" refers to Avis Budget Group, Inc. (Nasdaq: CAR), the parent company.').legal is None


# ---------- names ----------
@pytest.mark.parametrize("a, b", [
    ("Rivian Automotive, Inc.", "Rivian Automotive, Inc. / DE"), ("Core Scientific, Inc.", "Core Scientific, Inc./tx"), ("Allegiant Travel Company", "Allegiant Travel CO"),
    ("D. E. Shaw & Co., L.P.", "D E SHAW & CO LP"), ("AMAZON.COM;INC.", "Amazon.com, Inc."), ("The Boeing Company", "BOEING CO"), ("IREN Limited", "IREN Ltd")])
def test_spellings_of_one_legal_name_are_equal(a, b):
    assert names.exact(a) == names.exact(b)


@pytest.mark.parametrize("a, b", [("TORO CO", "TORO CORP."), ("RIO TINTO LTD", "RIO TINTO PLC"), ("Cohere Inc.", "COHERENT CORP."), ("Lucid Group, Inc.", "Lucid Diagnostics Inc.")])
def test_different_companies_are_not_equal(a, b):
    assert names.exact(a) != names.exact(b)


def test_the_short_form_drops_group_and_holdings():
    assert names.short("American Airlines Group Inc.") == names.short("AMERICAN AIRLINES;INC.") == "AMERICANAIRLINES"
    assert names.short("Frontier Group Holdings, Inc.") != names.short("FRONTIER COMMUNICATIONS CORPORATION")


# ---------- the SEC's list ----------
LISTED = [(1874178, "RIVN", "Rivian Automotive, Inc. / DE"), (1050446, "MSTR", "Strategy Inc"), (1050446, "STRK", "Strategy Inc"), (1144879, "APLD", "Applied Digital Corp."),
          (1038683, "RYAAY", "RYANAIR HOLDINGS PLC"), (1878848, "IREN", "IREN Ltd"), (820318, "COHR", "COHERENT CORP."), (737758, "TTC", "TORO CO"), (1941131, "TORO", "TORO CORP."),
          (92380, "LUV", "SOUTHWEST AIRLINES CO"), (111, "BICA", "Brookfield Corp"), (222, "BICB", "Brookfield Corp")]
TICKERS = json.dumps({str(i): dict(cik_str=cik, ticker=ticker, title=title) for i, (cik, ticker, title) in enumerate(LISTED)}).encode()


def record(inc="DE", business="CA", former=(), name=""):
    return json.dumps({"name": name, "stateOfIncorporation": inc, "addresses": {"business": {"stateOrCountry": business}}, "formerNames": [{"name": n} for n in former],
                       "filings": {"recent": {}}}).encode()


def match(question, rules, **sec):
    return identify.match(identify.named(question, rules), lambda name, url: TICKERS if "company_tickers" in url else record(**sec))


def test_a_ticker_and_name_that_agree_with_the_sec_leave_no_doubt():
    found = match("Will Rivian announce bankruptcy before 2027?", RIVIAN)
    assert (found.company.name, found.company.cik, found.company.us, found.doubts) == ("Rivian Automotive", 1874178, True, ())
    assert "RIVN" in found.how


def test_an_exact_legal_name_is_enough_without_a_ticker():
    found = match("Will Applied Digital default before 2028?", APPLIED)
    assert (found.company.cik, found.doubts) == (1144879, ())


def test_former_names_are_looked_for_in_the_cds_files_too():
    found = match("Will MicroStrategy announce bankruptcy before 2027?", STRATEGY, former=["MICROSTRATEGY Inc"])
    assert {names.short(n) for n in found.company.names} == {"STRATEGY", "MICROSTRATEGY"}


def test_a_ticker_that_belongs_to_a_differently_named_company_is_a_doubt():
    found = match("Will Rivian announce bankruptcy before 2027?", RIVIAN.replace("RIVN", "COHR"))
    assert any("COHERENT" in d for d in found.doubts)


def test_a_name_shared_by_two_companies_is_a_doubt():
    found = match("Will Brookfield default before 2028?", '"Brookfield": Brookfield Corporation, or its successor.')
    assert found.company.cik is None
    assert any("2 companies" in d for d in found.doubts)


def test_a_company_the_sec_does_not_list_is_never_accepted_alone():
    found = match("Will OpenAI announce bankruptcy before 2027?", OPENAI)
    assert (found.company.name, found.company.cik, found.company.us) == ("OpenAI Group", None, None)
    assert any("not in the SEC's list" in d for d in found.doubts)


def test_a_similar_name_is_not_a_match():
    found = match("Will Cohere default before 2028?", '"Cohere": Cohere Inc., or its successor.')
    assert found.company.cik is None


def test_a_name_from_the_question_alone_is_a_doubt():
    found = match("Will Toro file for bankruptcy by June 30, 2027?", "Resolves to Yes on a filing.")
    assert any("do not say which legal company" in d for d in found.doubts)


def test_a_market_that_names_no_company_has_none():
    found = match("Major CEX insolvent in 2026?", "Binance, Coinbase, Bybit, OKX, or Kraken filing for bankruptcy.")
    assert found.doubts


# ---------- country ----------
@pytest.mark.parametrize("inc, business, us", [("DE", "CA", True), ("TX", "TX", True), ("C3", None, False), ("P7", None, False), ("", "CA", True), ("L2", "NY", None), ("", "", None), ("NV", "C1", True)])
def test_the_country_comes_from_the_sec_record(inc, business, us):
    assert match("Will Rivian announce bankruptcy before 2027?", RIVIAN, inc=inc, business=business).company.us is us


@pytest.mark.parametrize("question, rules", [("Will Wizz Air file for bankruptcy by December 31, 2027?", WIZZ), ("Will Mistral AI default before 2028?", '"Mistral AI": Mistral AI SAS, or its successor.'),
                                             ("Will Ryanair file for bankruptcy by December 31, 2027?", RYANAIR)])
def test_a_foreign_legal_form_is_not_a_us_company(question, rules):
    assert match(question, rules, inc="", business="").company.us is False


def test_an_unknown_country_is_a_doubt():
    assert any("US company" in d for d in match("Will Rivian announce bankruptcy before 2027?", RIVIAN, inc="", business="").doubts)


# ---------- typed by hand ----------
@pytest.mark.parametrize("typed", ["RIVN", "rivn", "1874178", " CIK0001874178 "])
def test_a_ticker_or_cik_typed_by_hand_finds_the_company(typed):
    found = identify.look_up(typed, lambda name, url: TICKERS if "company_tickers" in url else record())
    assert (found.company.name, found.company.cik, found.doubts) == ("Rivian Automotive", 1874178, ())


def test_an_unknown_ticker_typed_by_hand_finds_nothing():
    assert identify.look_up("ZZZZ", lambda name, url: TICKERS) is None
