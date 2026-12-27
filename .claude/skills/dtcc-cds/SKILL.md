---
name: dtcc-cds
description: Use when reading DTCC public single-name CDS trade files (pddata.dtcc.com, SEC_CUMULATIVE_CREDITS), turning upfront payments into spreads, or working out why a CDS trade was rejected or its sign is unsettled. Covers field names, traps in the data and the checks that caught them.
---

# DTCC single-name CDS trades

Learned from 90 daily files, September to December 2026. The working code is `src/cdspoly/sources/dtcc.py`; its tests are `tests/unit/test_dtcc.py`.
These are trades, not quotes. No recent trade means no price.

## Files

- One zip a day, one CSV inside: `https://pddata.dtcc.com/ppd/api/report/cumulative/sec/SEC_CUMULATIVE_CREDITS_{YYYY}_{MM}_{DD}.zip`
- Status 404 means not published yet. Any other failure is a fault: stop, or thin evidence will pass for a quiet market.
- A published file does not change, so download it once. A block page can arrive with status 200: check that the body starts with `PK`.
- Do not copy code from `kawaskijt/DTCC_CDS`. It has no licence.

## Fields

| Field | Note |
|---|---|
| `Dissemination Identifier`, `Original Dissemination Identifier` | A record and the record it changes. Follow the chain back to the first |
| `Action type` | `NEWT` new, `CORR` and `REVI` replace, `EROR` cancels |
| `Event type` | `TRAD` is a real trade. Others are novations, terminations and so on |
| `UPI FISN` | Ends with `CDS Corp SN Sr` for a senior single-name CDS |
| `Underlying Asset Name`, `UPI Underlier Name` | May hold a bond description instead of the company |
| `Underlier ID-Leg 1` | A six-character reference entity code, a nine-character one starting with it, or a bond's ISIN, whose characters 3 to 8 are the issuer's code. Several can be joined with `;` |
| `Execution Timestamp`, `Expiration Date` | UTC time; maturity |
| `Notional amount-Leg 1` | Has commas. A final `+` means capped: the true size is larger |
| `Fixed rate-Leg 1` | Coupon, 0.01 or 0.05 |
| `Spread-Leg 1`, `Spread notation-Leg 1` | Notation `4` is basis points, otherwise a fraction |
| `Other payment amount`, `Other payment type` | `UFRO` is an upfront. The amount has no sign |
| `Package indicator`, `Platform identifier` | `TRUE` is part of a package; venue |

## Traps

1. **Who paid is not published.** An upfront gives two possible spreads. Settle it only with other trades in the same company, close in date (30 days) and maturity (2 years). If they do not settle it, show both. Never pick one quietly.
2. **Capped or wrong notional.** An upfront divided by a capped notional is wrong. So is one above the notional, up to 270,000 times it, often because the notional was typed as `5`. Reject both. A bad upfront also looks like its sign is settled, so it pushes good unsettled trades aside.
3. **Accrued interest is inside the upfront.** It builds up from the last 20 March, June, September or December, to 1.25 points on a 5% coupon. Remove it first.
4. **Index trades split into members** without the package flag, up to 125 companies at one identical payment. Reject a payment seen for two or more companies on a day. Skip amounts that are a multiple of 1,000: those repeat by chance.
5. **Spread field.** Units are mixed and some values contradict the upfront. Reject what is outside 5 to 5,000 bp or what the upfront rules out.
6. **The same trade can be reported twice** under different identifiers. Compare time, maturity, notional, payment and spread.
7. **An upfront fixes the price, not the spread.** Refit the default rate at each recovery level. A large upfront makes high recovery impossible: 89 points means at most about 11%.

## Checks that worked

- Hide trades that report a spread, settle their sign from the others, and compare: 47 of 48 right. Without same-day evidence, 40 of 41, with 17 left open.
- Work one company by hand from the raw rows and compare every step.
- Count rejections by reason. A sudden change in one reason usually means the format moved.
- Rebuild a report offline and compare it word for word with the live one.
