"""manual_inputs.yaml: ratings and bond spreads typed in by hand, each with its date and source."""
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .settings import read_yaml

BUCKETS = ("AAA", "AA", "A", "BBB", "BB", "B", "CCC")


class ManualError(ValueError):
    pass


@dataclass(frozen=True)
class Rating:
    bucket: str
    detail: str
    date: date
    source: str


@dataclass(frozen=True)
class Bond:
    spread: float                   # over Treasuries, as a fraction
    detail: str
    date: date
    source: str
    secured: bool                   # backed by assets, so its spread says less about default


@dataclass(frozen=True)
class Manual:
    rating: Rating | None = None
    bond: Bond | None = None


def _entry(company, kind, values, needed):
    if missing := [k for k in needed if values.get(k) in (None, "")]:
        raise ManualError(f"manual_inputs.yaml: {company} {kind} has no {', '.join(missing)}")
    if not isinstance(values["date"], date):
        raise ManualError(f"manual_inputs.yaml: {company} {kind} date must look like 2026-12-26, not {values['date']!r}")
    return values


def load_manual(path, companies):
    """Entries by company key. Every key must be a company in the registry."""
    if not Path(path).exists():
        return {}
    data = read_yaml(path, ManualError) or {}
    found = {}
    for key, entry in data.items():
        if key not in companies:
            raise ManualError(f"manual_inputs.yaml: {key} is not a company in registry.yaml")
        rating = bond = None
        if r := entry.get("rating"):
            _entry(key, "rating", r, ("bucket", "detail", "date", "source"))
            if r["bucket"] not in BUCKETS:
                raise ManualError(f"manual_inputs.yaml: {key} rating bucket must be one of {', '.join(BUCKETS)}, not {r['bucket']}")
            rating = Rating(r["bucket"], str(r["detail"]), r["date"], str(r["source"]))
        if b := entry.get("bond"):
            _entry(key, "bond", b, ("spread_bp", "detail", "date", "source", "secured"))
            if not isinstance(b["secured"], bool):
                raise ManualError(f"manual_inputs.yaml: {key} bond secured must be true or false, not {b['secured']!r}")
            if not 1 <= b["spread_bp"] <= 20000:
                raise ManualError(f"manual_inputs.yaml: {key} bond spread_bp must be in basis points, not {b['spread_bp']}")
            bond = Bond(b["spread_bp"] / 1e4, str(b["detail"]), b["date"], str(b["source"]), b["secured"])
        found[key] = Manual(rating, bond)
    return found
