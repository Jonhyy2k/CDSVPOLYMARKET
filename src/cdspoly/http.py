"""One plain GET. No logins, no proxies."""
import gzip
import os
import unicodedata
import urllib.error
import urllib.request
from urllib.parse import urlsplit

GENERIC = "python-http-client/1.0"


class SourceUnavailable(RuntimeError):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def read_contact(home):
    """The name and email the SEC asks automated tools for: SEC_CONTACT in the environment, or in {home}/.env."""
    if contact := os.environ.get("SEC_CONTACT"):
        return contact
    try:
        lines = (home / ".env").read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return None
    return next((l.split("=", 1)[1].strip().strip("\"'") for l in lines if l.startswith("SEC_CONTACT=")), None)


def client_name(url, contact):
    """What to call ourselves. The contact goes to the SEC over https and to nobody else."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme != "https" or not (host == "sec.gov" or host.endswith(".sec.gov")):
        return GENERIC
    if not contact or "@" not in contact:
        raise SourceUnavailable("the SEC asks automated tools for a name and email. Set SEC_CONTACT in the environment or in .env")
    return unicodedata.normalize("NFKD", contact).encode("ascii", "ignore").decode()       # headers cannot carry accents


class _SameSite(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only within the site that was asked, so that a contact cannot be passed on."""

    def redirect_request(self, request, fp, code, msg, headers, newurl):
        old, new = urlsplit(request.full_url), urlsplit(newurl)
        if (old.scheme, old.hostname) != (new.scheme, new.hostname):
            raise SourceUnavailable(f"{old.hostname} sent the request to another site, {new.hostname}. It may be blocked on this network.")
        return super().redirect_request(request, fp, code, msg, headers, newurl)


_open = urllib.request.build_opener(_SameSite).open


def download(url, contact=None):
    site = urlsplit(url).hostname
    request = urllib.request.Request(url, headers={"User-Agent": client_name(url, contact), "Accept": "*/*", "Accept-Encoding": "gzip"})
    try:
        with _open(request, timeout=30) as response:
            body = response.read()
    except urllib.error.HTTPError as problem:
        raise SourceUnavailable(f"{site} answered with status {problem.code} for {url}", problem.code) from problem
    except OSError as problem:
        raise SourceUnavailable(f"{site} could not be reached: {problem}. It may be blocked on this network.") from problem
    return gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body
