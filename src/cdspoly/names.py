"""Company names in one spelling, so that 'Rivian Automotive, Inc. / DE' and 'RIVIAN AUTOMOTIVE;INC.' compare as equal."""
import re
from functools import lru_cache

_FORMS = {"INCORPORATED": "INC", "CORPORATION": "CORP", "COMPANY": "CO", "LIMITED": "LTD"}
FOREIGN = {"PLC", "NV", "BV", "SA", "SAS", "SE", "AG", "GMBH", "ASA", "AS", "AB", "OYJ", "SPA", "KK"}     # legal forms US states do not have
_LEGAL = {"INC", "CORP", "CO", "LTD", "LLC", "LP", "LLP", "PBC"} | FOREIGN
_GROUP = {"GROUP", "HOLDINGS", "HOLDING"}


def words(name):
    text = re.sub(r"\s*/\s*[A-Z]{2,3}\s*/?\s*$", "", name.upper().replace(";", " ").replace("&", " AND "))      # the SEC adds ' / DE' to some names
    text = re.sub(r"[.'’]", "", text)
    found = [_FORMS.get(w, w) for w in re.sub(r"[^A-Z0-9]+", " ", text).split()]
    return found[1:] if len(found) > 1 and found[0] == "THE" else found


def _trim(found, endings):
    while len(found) > 1 and found[-1] in endings:
        found = found[:-1]
    return found


def exact(name):
    """The full legal name, form included."""
    return " ".join(words(name))


def strict(name):
    """Without its legal form."""
    return "".join(_trim(words(name), _LEGAL | {"AND"}))


@lru_cache(maxsize=None)                # DTCC files repeat the same few thousand names
def short(name):
    """Without its legal form, 'Group' or 'Holdings': a parent and its main subsidiary often share this."""
    return "".join(_trim(words(name), _LEGAL | {"AND"} | _GROUP))


def form(name):
    last = (words(name) or [""])[-1]
    return last if last in _LEGAL else None


def display(name):
    """As written, without the legal form."""
    parts = re.sub(r"\s*/\s*[A-Za-z]{2,3}\s*/?\s*$", "", name).split()
    while len(parts) > 1 and (parts[-1] == "&" or (words(parts[-1]) or [""])[0] in _LEGAL):
        parts.pop()
    return " ".join(parts).rstrip(",")
