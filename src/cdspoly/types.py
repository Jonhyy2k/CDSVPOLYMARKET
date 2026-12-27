"""Objects passed between stages."""
from dataclasses import dataclass, field
from datetime import date, datetime


@dataclass(frozen=True)
class Source:
    name: str
    url: str
    retrieved_at: datetime


@dataclass(frozen=True)
class Company:
    key: str
    name: str
    cik: int | None                     # None for a company the SEC does not list
    us: bool | None                     # None when unknown; a report needs True
    dtcc_names: tuple[str, ...] = ()    # patterns searched for in DTCC names
    red6: str | None = None             # six-character CDS reference entity code
    debt_tags: dict | None = None       # the company's own XBRL tags for debt, if it uses them
    names: tuple[str, ...] = ()         # legal names, now and before, that DTCC may use


@dataclass(frozen=True)
class CdsTrade:
    """One trade after corrections. A trade that cannot be used keeps the reason in `rejected`."""
    id: str
    executed: datetime
    maturity: date | None
    coupon: float | None
    notional: str                       # as published; "+" means the true size is larger
    venue: str
    rejected: str | None = None
    cash: float | None = None           # upfront as a fraction of notional, unsigned
    reported_spread: float | None = None
    # One entry per possible sign, tighter first. `clean` excludes accrued interest and is empty for trades quoted as a
    # spread. A spread of None means the price is above what a CDS can pay at 40% recovery.
    clean: tuple[float, ...] = ()
    spreads: tuple[float | None, ...] = ()
    settled_by: str | None = None

    @property
    def traded(self):
        return self.executed.date()

    @property
    def settled(self):
        return self.rejected is None and len(self.spreads) == 1
