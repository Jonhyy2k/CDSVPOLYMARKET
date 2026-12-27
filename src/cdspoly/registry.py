"""registry.yaml: which market is about which company. Written by hand or by run.py; anything odd in it is an error."""
import json
import os
import re
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

from .settings import read_yaml
from .types import Company

KINDS = ("filing", "broad default")


class RegistryError(ValueError):
    pass


@dataclass(frozen=True)
class Entry:
    company: Company
    kind: str
    cutoff: date
    confirmed: bool


def load_registry(path):
    data = read_yaml(path, RegistryError)
    companies = {}
    for key, c in data["companies"].items():
        try:
            companies[key] = Company(key=key, name=c["name"], cik=c["cik"], us=c["us"], dtcc_names=tuple(c.get("dtcc_names", ())), red6=c.get("red6"), names=tuple(c.get("names", ())),
                                     debt_tags={f"debt_{when}": tuple(tags) for when, tags in c["debt_tags"].items()} if "debt_tags" in c else None)
        except KeyError as missing:
            raise RegistryError(f"company {key} has no {missing}") from None
        if not isinstance(c["us"], bool):
            raise RegistryError(f"company {key}: us must be true or false, not {c['us']!r}")
        if not companies[key].dtcc_names and not companies[key].names:
            raise RegistryError(f"company {key} needs names or dtcc_names, to find its CDS trades")
    entries = {}
    for slug, m in data["markets"].items():
        if m.get("company") not in companies:
            raise RegistryError(f"{slug}: no company called {m.get('company')!r}")
        if m.get("kind") not in KINDS:
            raise RegistryError(f"{slug}: kind must be one of {KINDS}, not {m.get('kind')!r}")
        if not isinstance(m.get("cutoff"), date):
            raise RegistryError(f"{slug}: cutoff must be a date like 2027-12-31, not {m.get('cutoff')!r}")
        entries[slug] = Entry(companies[m["company"]], m["kind"], m["cutoff"], m.get("confirmed") is True)
    return entries


def _lines(slug, entry, new_company):
    """The YAML for a market, and for its company if that is new. Names come from outside, so every text is quoted."""
    text = lambda value: json.dumps(value, ensure_ascii=False)
    c = entry.company
    company = f"  {text(c.key)}: {{name: {text(c.name)}, cik: {text(c.cik)}, us: {text(c.us)}, names: {text(list(c.names))}}}" if new_company else None
    return company, f"  {text(slug)}: {{company: {text(c.key)}, kind: {entry.kind}, cutoff: {entry.cutoff.isoformat()}, confirmed: {text(entry.confirmed)}}}"


def save(path, slug, entry):
    """Add a market, or mark a listed one as confirmed, leaving every other line as it is. The file changes only if it then reads back as intended."""
    path = Path(path)
    before, original = load_registry(path), path.read_bytes().decode("utf-8")
    end = "\r\n" if "\r\n" in original else "\n"
    lines = original.replace("\r\n", "\n").rstrip("\n").split("\n")
    if slug in before:
        if replace(before[slug], confirmed=entry.confirmed) != entry:
            raise RegistryError(f"{slug} is already in registry.yaml with other details. Change it there by hand.")
        lines = [re.sub(r"confirmed: false", "confirmed: true", l, count=1) if entry.confirmed and l.strip().startswith((f"{slug}:", f'"{slug}":')) else l for l in lines]
    else:
        known = {e.company.key: e.company for e in before.values()}
        if known.get(entry.company.key, entry.company) != entry.company:
            raise RegistryError(f"registry.yaml already has another company called {entry.company.key}")
        company, market = _lines(slug, entry, entry.company.key not in known)
        if company:
            at = lines.index("markets:")
            while not lines[at - 1].strip():
                at -= 1
            lines.insert(at, company)
        lines.append(market)
    draft = path.with_name(path.name + ".new")
    draft.write_bytes((end.join(lines) + end).encode("utf-8"))
    try:
        if load_registry(draft) != before | {slug: entry}:
            raise RegistryError("registry.yaml was not changed: the new entry did not read back as intended")
        os.replace(draft, path)
    finally:
        draft.unlink(missing_ok=True)
