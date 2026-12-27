from datetime import date

import pytest
from dtcc_rows import as_zip, follow_up, row

from cdspoly.sources import dtcc
from cdspoly.types import Company

ASOF = date(2026, 12, 26)
AMERICAN = Company(key="american", name="American Airlines", cik=6201, us=True, dtcc_names=(r"\bAMERICAN AIRLINES\b",), red6="025ADX")


def trades(*rows):
    return dtcc.company_trades(dtcc.latest_versions(list(rows)), AMERICAN, ASOF, rate=0.04)


def only(*rows):
    result = trades(*rows)
    assert len(result) == 1
    return result[0]


# ---------- reading ----------
def test_reads_records_from_a_downloaded_zip():
    record = row()
    assert dtcc.read_zip(as_zip([record])) == [record]


# ---------- corrections and cancellations ----------
def test_a_cancelled_trade_is_rejected():
    first = row()
    assert only(first, follow_up(first, "EROR")).rejected == "cancelled"


def test_a_correction_replaces_the_original_price():
    first = row(upfront="999999.00000")
    trade = only(first, follow_up(first, "CORR", upfront="116668.00000"))
    assert trade.rejected is None
    assert trade.cash == pytest.approx(0.029167)


def test_a_correction_that_arrives_after_a_cancellation_restores_the_trade():
    first = row()
    cancel = follow_up(first, "EROR", at="2026-12-17T09:00:00Z")
    fixed = follow_up(cancel, "CORR", at="2026-12-17T10:00:00Z", name="American Airlines Group Inc.", underlier="025ADX")
    assert only(first, cancel, fixed).rejected is None


def test_records_are_applied_in_time_order_whatever_order_they_arrive_in():
    first = row()
    late = follow_up(first, "CORR", at="2026-12-18T10:00:00Z", upfront="200000.00000")
    early = follow_up(first, "CORR", at="2026-12-17T10:00:00Z", upfront="100000.00000")
    assert only(late, first, early).cash == pytest.approx(0.05)


def test_an_event_on_a_trade_from_before_the_window_is_not_a_new_trade():
    assert trades(row(action="MODI", replaces="1234")) == []


def test_an_early_termination_does_not_erase_the_price_that_was_traded():
    first = row()
    assert only(first, follow_up(first, "TERM", event="ETRM")).rejected is None


# ---------- which trades count ----------
@pytest.mark.parametrize("change, reason", [
    (dict(product="NA/CDS Corp SN Sub"), "not a senior single-name CDS"),
    (dict(product="NA/CDS Corp SN"), "not a senior single-name CDS"),
    (dict(event="NOVA"), "not a new trade (NOVA)"),
    (dict(package="TRUE"), "part of a package"),
    (dict(maturity="2026-12-20"), "already matured"),
    (dict(payment="UWIN"), "payment is not an upfront"),
    (dict(upfront="", payment=""), "no price reported"),
    (dict(coupon="6.375"), "no spread and no standard coupon"),
    (dict(notional="5,000,000+"), "upfront on a capped notional"),
    (dict(notional="5"), "upfront larger than the notional"),
    (dict(upfront="4000001.00000"), "upfront larger than the notional"),
    (dict(spread="60.56", notation="3"), "spread in unclear units"),
    (dict(spread="0.0091", notation="3", upfront="3600000.00000"), "spread contradicts the upfront")])
def test_unusable_trades_are_kept_with_the_reason(change, reason):
    assert only(row(**change)).rejected == reason


def test_a_capped_trade_is_usable_when_it_reports_a_spread():
    trade = only(row(notional="5,000,000+", spread="0.0455", notation="3", coupon=""))
    assert trade.rejected is None
    assert trade.spreads == (0.0455,)


def test_a_spread_in_basis_points_is_converted():
    assert only(row(spread="455", notation="4", coupon="", upfront="", payment="")).spreads == (0.0455,)


def test_the_same_trade_reported_twice_counts_once():
    result = trades(row(), row())
    assert [t.rejected for t in result] == [None, "reported twice"]


def test_a_payment_shared_with_another_company_is_an_index_split():
    other = dict(name="Carvana Co.", underlier="15AEEF", bond="SR NT 144A")
    assert only(row(upfront="55983.33000"), row(upfront="55983.33000", **other)).rejected == "same payment as another company (index split)"


def test_two_spellings_of_one_company_are_not_an_index_split():
    spellings = dtcc.latest_versions([row(name="ORACLE CORPORATION", underlier="68389X"), row(name="ORACLE COP", underlier="68389X")])
    assert dtcc.shared_payments(spellings) == set()


def test_a_trade_is_found_by_its_code_when_the_name_is_missing():
    assert only(row(name="", bond="SR NT CONV", underlier="025ADXAD4")).rejected is None


def test_another_company_is_not_picked_up():
    assert trades(row(name="AMERICAN EXPRESS COMPANY", underlier="025816")) == []


# ---------- who paid the upfront ----------
def test_an_unsigned_upfront_gives_two_spreads():
    tight, wide = only(row()).spreads
    assert (tight * 1e4, wide * 1e4) == (pytest.approx(455, abs=5), pytest.approx(612, abs=15))


def test_only_one_spread_when_the_seller_could_not_have_paid_that_much():
    trade = only(row(notional="1,000,000", upfront="300000.00000"))         # 30 points; the whole 5% coupon is worth about 23
    assert len(trade.spreads) == 1
    assert trade.settled_by == "only one sign is possible"


def test_other_trades_in_the_company_settle_the_sign():
    unsigned = row()
    reported = row(spread="0.0460", notation="3", coupon="", upfront="", payment="", executed="2026-12-10T15:00:00Z")
    settled = {t.id: t for t in dtcc.settle_signs(trades(unsigned, reported))}[unsigned["Dissemination Identifier"]]
    assert settled.spreads == (pytest.approx(0.0455, abs=5e-4),)
    assert "1 other trade" in settled.settled_by


def test_the_sign_stays_open_without_other_evidence():
    assert len(dtcc.settle_signs(trades(row(), row(executed="2026-12-17T10:00:00Z", upfront="120000.00000")))[0].spreads) == 2


@pytest.mark.parametrize("evidence", [
    dict(spread="0.0460", executed="2026-10-20T15:00:00Z"),         # too long ago
    dict(spread="0.0460", maturity="2028-12-20"),                   # maturity too far away
    dict(spread="0.0530"),                                          # halfway between the two candidates
    dict(spread="0.1500")])                                         # far from both
def test_weak_evidence_does_not_settle_the_sign(evidence):
    other = row(**{"notation": "3", "coupon": "", "upfront": "", "payment": "", "executed": "2026-12-10T15:00:00Z", **evidence})
    unsigned = row()
    result = {t.id: t for t in dtcc.settle_signs(trades(unsigned, other))}
    assert len(result[unsigned["Dissemination Identifier"]].spreads) == 2


def test_a_settled_trade_can_settle_an_earlier_one():
    # evidence on 14 Dec settles 25 Nov, which then settles 1 Nov (too far from 14 Dec on its own)
    evidence = row(spread="0.0460", notation="3", coupon="", upfront="", payment="", executed="2026-12-14T15:00:00Z")
    middle = row(executed="2026-11-25T15:00:00Z", upfront="100000.00000")
    early = row(executed="2026-11-01T15:00:00Z", upfront="80000.00000")
    result = {t.id: t for t in dtcc.settle_signs(trades(evidence, middle, early))}
    assert len(result[early["Dissemination Identifier"]].spreads) == 1


def test_an_upfront_too_large_for_40_percent_recovery_is_kept_but_has_no_spread():
    trade = only(row(notional="2,000,000", upfront="1780922.00000"))
    assert trade.rejected is None
    assert trade.spreads == (None,)
    assert trade.clean == (pytest.approx(0.8905 + 0.0122, abs=1e-3),)


# ---------- finding a company without a hand-made entry ----------
RIVIAN = Company(key="rivian", name="Rivian Automotive", cik=1874178, us=True, names=("Rivian Automotive, Inc.", "Rivian Automotive, Inc. / DE"))


def found(company, *rows):
    return dtcc.company_trades(dtcc.latest_versions(list(rows)), company, ASOF, rate=0.04)


def rivian(**changes):
    return row(**{"name": "RIVIAN AUTOMOTIVE;INC.", "underlier": "7A1BC2", **changes})


def test_a_company_is_found_by_its_legal_name():
    assert len(found(RIVIAN, rivian(), row(name="OTHER CO", underlier="XXXXXX"))) == 1


def test_a_longer_name_that_starts_the_same_is_another_company():
    frontier = Company(key="frontier", name="Frontier Group Holdings", cik=1670076, us=True, names=("Frontier Group Holdings, Inc.",))
    assert found(frontier, row(name="FRONTIER COMMUNICATIONS CORPORATION", underlier="35906A")) == []


def test_trades_that_name_only_the_bond_are_found_through_the_issuer_code():
    named = [rivian(underlier="US76954A1034"), rivian(underlier="US76954A1034;7A1BC2AA1", executed="2026-12-15T10:00:00Z")]
    only_bond = row(name="US76954A1034", underlier="US76954A1034", bond="SR NT", executed="2026-12-18T10:00:00Z")
    only_reference = row(name="", underlier="7A1BC2AA1", bond="SR NT", executed="2026-12-19T10:00:00Z")
    assert len(found(RIVIAN, *named, only_bond)) == 3
    assert len(found(RIVIAN, *named, rivian(executed="2026-12-14T10:00:00Z"), only_reference)) == 4


def test_a_code_seen_once_with_the_name_is_not_enough():
    assert len(found(RIVIAN, rivian(underlier="999999"), row(name="", underlier="999999", bond="NT"))) == 1


def test_a_code_that_mostly_stands_for_someone_else_is_not_used():
    mistakes = [rivian(underlier="345370", executed=f"2026-12-1{n}T10:00:00Z") for n in (4, 5)]
    ford = [row(name="FORD MOTOR COMPANY", underlier="345370", executed=f"2026-12-1{n}T11:00:00Z") for n in range(1, 9)]
    assert len(found(RIVIAN, *mistakes, *ford)) == 2


def test_spelling_variants_and_bond_numbers_do_not_count_against_a_code():
    oracle = Company(key="oracle", name="Oracle", cik=1341439, us=True, names=("ORACLE CORP",))
    rows = [row(name=name, underlier="6EC42L", bond="NT", executed=f"2026-12-1{n}T10:00:00Z") for n, name in
            enumerate(("ORACLE CORPORATION", "ORACLE CORPORATION", "ORACLECOP", "6EC42LAD6", "ORACLECOP"))]
    assert len(found(oracle, *rows)) == 5


def test_the_names_a_company_was_found_under_can_be_shown():
    reports = dtcc.latest_versions([rivian(), rivian(executed="2026-12-15T10:00:00Z"), row(name="OTHER CO", underlier="XXXXXX")])
    assert dtcc.found_as(reports, RIVIAN) == ("RIVIAN AUTOMOTIVE INC.",)
    assert dtcc.found_as([], RIVIAN) == ()


def test_only_senior_cds_count_as_names_a_company_was_found_under():
    loan = rivian(name="RIVIAN AUTOMOTIVE INC", product="NA/CDS Corp Loan")
    assert dtcc.found_as(dtcc.latest_versions([loan]), RIVIAN) == ()
