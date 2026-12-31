"""The only code that contacts an employer's site.

GET only, no cookies, no sign-in, one request at a time, at least 5 seconds apart per
host, robots.txt first. A refusal is never retried or worked around.
"""

from __future__ import annotations

import gzip
import http.client
import re
import ssl
import urllib.error
import urllib.request
import urllib.robotparser
import zlib
from dataclasses import dataclass, field
from urllib.parse import quote, urljoin, urlsplit

from . import ROBOTS_NAME, USER_AGENT
from .clock import to_local
from .config import Employer, NeverContact
from .html_tree import parse_html
from .text import clean, words

MIN_GAP = 5.0
MAX_CRAWL_DELAY = 300.0                 # a slower site can't be read within a check
TIMEOUT = 30
MAX_BYTES = 30_000_000
MAX_REDIRECTS = 3

# Ashby answers 401 for robots.txt on its documented public feed. Only a 401, and only
# on this host. If it ever publishes rules, they are followed.
ROBOTS_401_IS_FINE = frozenset({"api.ashbyhq.com"})

# Never requested, whatever robots.txt says.
NEVER_PATHS = {"radancy": ("/search-jobs",), "successfactors": ("/services/",),
               "career_pages": ("/jobs/search",)}


class FetchError(Exception):
    """Base class. str() is short, clean, and safe to show."""


class Refused(FetchError):
    """403, 429, or a bot check: the employer stops until you clear it."""


class Disallowed(FetchError):
    """robots.txt doesn't allow the address."""


class Unreachable(FetchError):
    """Timeout, connection error, or 5xx: try again at the next check."""


class BadAddress(FetchError):
    """The address is gone, moved to another host, or isn't one this employer may use."""


class HostSkipped(FetchError):
    """This host refused another employer earlier in this check."""


@dataclass
class Response:
    status: int
    headers: dict[str, str] = field(default_factory=dict)      # lowercase names
    body: bytes = b""


def _location(reply: Response) -> str:
    """Where a redirect leads. Some sites send UTF-8 here, which http.client reads as Latin-1."""
    value = reply.headers.get("location", "")
    try:
        return value.encode("latin-1").decode("utf-8")
    except UnicodeError:
        return value


# --- the network ------------------------------------------------------------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def network_get(url: str) -> Response:
    """One real GET. Redirects come back as they are; nothing is retried."""
    opener = urllib.request.build_opener(
        _NoRedirect, urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    url = quote(url, safe="%/:=&?~#+!$,;'@()*[]")        # sitemaps may hold non-English letters
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method="GET")
    try:
        try:
            reply = opener.open(request, timeout=TIMEOUT)
        except urllib.error.HTTPError as exc:
            reply = exc
        with reply:
            body = reply.read(MAX_BYTES + 1)
            return Response(reply.status, {k.lower(): v for k, v in reply.headers.items()}, body)
    except (OSError, http.client.HTTPException) as exc:
        reason = getattr(exc, "reason", None) or exc
        raise Unreachable(clean(f"{type(reason).__name__}: {reason}", 120)) from None


# --- bot checks -------------------------------------------------------------

_BOT_TITLES = re.compile(
    r"\s*(just a moment|attention required|access denied|access to this page has been denied|"
    r"pardon our interruption|robot check|bot verification|human verification|"
    r"are you (a )?(robot|human)|verify (that )?you are|security check\b|captcha|"
    r"request unsuccessful|ddos protection|checking your browser)", re.I)
_BOT_PHRASES = (
    "verify you are human", "verify that you are human", "verify you are a human",
    "verify you are not a robot", "confirm you are human", "confirm you are not a robot",
    "are you a robot", "are you a human", "i am not a robot", "im not a robot", "captcha",
    "unusual traffic", "automated requests", "checking your browser", "incapsula incident id",
    "enable javascript and cookies to continue", "press and hold to confirm")
_BOT_CODE = re.compile(
    rb"_cf_chl_opt|cf-chl-|px-captcha|captcha-delivery\.com|awswafcaptcha|gokuprops", re.I)
_CAPTCHA_BOX = re.compile(rb"class=[\"'][^\"']*(g-recaptcha|h-captcha|cf-turnstile)", re.I)
_LOOKS_LIKE_HTML = re.compile(rb"<(!doctype|html|head|title|body|div|script)\b", re.I)
_SHORT_PAGE = 2500                        # a bot check says little; a job page says a lot
_BARE_PAGE = 600                          # a CAPTCHA box alone counts only on a nearly empty page


# A firewall's silent challenge can be a 202 with no page at all, even after several normal
# pages. No list or job page has a reason to answer 202, so any 202 is a refusal.
_CHALLENGE_HEADERS = {"x-amzn-waf-action", "cf-mitigated"}


def mentions_human_check(body: bytes) -> bool:
    """For a page that couldn't be parsed: does its visible text ask for a human check?"""
    if not _LOOKS_LIKE_HTML.search(body[:20_000]):
        return False
    padded = words(parse_html(body[:2_000_000].decode("utf-8", errors="replace")).text())
    return any(f" {phrase} " in padded for phrase in _BOT_PHRASES if phrase != "captcha")


def looks_like_bot_check(body: bytes) -> bool:
    """A bot check served in place of the page. Loading a reCAPTCHA script on an
    ordinary page doesn't count; employers do that on application forms."""
    start = body[:300].lstrip().lower()
    if start.startswith((b"<?xml", b"<urlset", b"<rss")):
        return False
    if start.startswith((b"{", b"[")):
        return len(body) < _SHORT_PAGE and bool(_BOT_CODE.search(body))
    if not _LOOKS_LIKE_HTML.search(body[:20_000]):
        return False                      # robots.txt and other plain text
    root = parse_html(body[:2_000_000].decode("utf-8", errors="replace"))
    visible = root.text()
    title = next((" ".join(n.children) for n in root.nodes("title")
                  if all(isinstance(c, str) for c in n.children)), "")
    if len(visible) >= _SHORT_PAGE:
        return False
    padded = words(visible)
    return bool(_BOT_TITLES.match(title)) or bool(_BOT_CODE.search(body)) \
        or (len(visible) < _BARE_PAGE and bool(_CAPTCHA_BOX.search(body))) \
        or any(f" {phrase} " in padded for phrase in _BOT_PHRASES)


# --- robots.txt -------------------------------------------------------------

def parse_robots(text: str) -> urllib.robotparser.RobotFileParser:
    rules = urllib.robotparser.RobotFileParser()
    rules.parse(text.splitlines())
    return rules


def robots_allows(rules, url: str) -> bool:
    """Allowed for all agents and for this script's name. Both must agree."""
    return rules.can_fetch("*", url) and rules.can_fetch(ROBOTS_NAME, url)


# --- the fetcher ------------------------------------------------------------

class Fetcher:
    """One check's requests. `store` keeps each day's robots.txt copies."""

    def __init__(self, store, *, get=network_get, now, monotonic, sleep, log=lambda line: None,
                 never: NeverContact = NeverContact()):
        self._store, self._get, self.never = store, get, never
        self._now, self._monotonic, self._sleep, self._log = now, monotonic, sleep, log
        self._last: dict[str, float] = {}
        self._gap: dict[str, float] = {}
        self._rules: dict[str, tuple] = {}
        self._refused_hosts: dict[str, str] = {}
        self.requests = 0

    def fetch(self, employer: Employer, url: str) -> bytes:
        """The body of one list or job page, or a FetchError."""
        for _ in range(MAX_REDIRECTS + 1):
            host = self._check_address(employer, url)
            self._gap[host] = max(self._gap.get(host, MIN_GAP), employer.gap_seconds, MIN_GAP)
            if not robots_allows(self._robots(employer, host), url):
                raise Disallowed(f"robots.txt on {host} doesn't allow this address")
            reply = self._send(employer, host, url)
            if reply.status not in (301, 302, 303, 307, 308):
                break
            url = urljoin(url, _location(reply))
        else:
            raise BadAddress("the address keeps redirecting")
        if reply.status != 200:
            raise BadAddress(f"the address answered {reply.status}")
        return reply.body

    def refuse(self, employer: Employer) -> Refused:
        """For a page that got past the bot check but turned out to hold one."""
        self._refused_hosts[employer.host] = employer.name
        return Refused(f"{employer.host} showed a bot check")

    # -- one request --

    def _check_address(self, employer: Employer, url: str) -> str:
        try:
            parts = urlsplit(url)
            host = (parts.hostname or "").casefold()
            port = parts.port
        except ValueError:
            raise BadAddress("the address isn't valid") from None
        reason = self.never.reason(employer.name, f"https://{host}/")
        if reason:
            raise BadAddress(reason)
        if parts.scheme != "https" or "@" in parts.netloc or port not in (None, 443):
            raise BadAddress("the address isn't a plain https address")
        if host != employer.host and host not in employer.page_hosts:
            raise BadAddress(f"the address leads to another host, {clean(host, 80)}")
        for path in NEVER_PATHS.get(employer.reader, ()):
            if path in parts.path.casefold() + "/":
                raise Disallowed(f"{path} is never read")
        return host

    def _send(self, employer: Employer, host: str, url: str) -> Response:
        if host in self._refused_hosts:
            raise HostSkipped(f"{host} refused {self._refused_hosts[host]} in this check")
        if host in self._last:
            wait = self._last[host] + self._gap.get(host, MIN_GAP) - self._monotonic()
            if wait > 0:
                self._sleep(wait)
        self.requests += 1
        try:
            reply = self._get(url)
        finally:
            self._last[host] = self._monotonic()
        reply.body = _unzipped(reply)
        shown = f"https://{host}/ (address hidden)" if employer.private else clean(url, 200)
        self._log(f"GET {shown} {reply.status} {len(reply.body)} bytes")
        if reply.status in (403, 429):
            self._refused_hosts[host] = employer.name
            raise Refused(f"{host} answered {reply.status}")
        if reply.status == 202 or _CHALLENGE_HEADERS & set(reply.headers):
            self._refused_hosts[host] = employer.name
            raise Refused(f"{host} answered {reply.status} with a bot check in place of the page")
        if looks_like_bot_check(reply.body):
            self._refused_hosts[host] = employer.name
            raise Refused(f"{host} showed a bot check")
        if reply.status >= 500:
            raise Unreachable(f"{host} answered {reply.status}")
        if len(reply.body) > MAX_BYTES:
            raise BadAddress("the reply is too large")
        return reply

    # -- robots.txt, once a day per host --

    def _robots(self, employer: Employer, host: str):
        if host in self._rules:
            return self._rules[host]
        day = f"{to_local(self._now()):%Y-%m-%d}"
        saved = self._store.robots(host, day)
        if saved is None:
            saved = self._read_robots(employer, host)
            self._store.save_robots(host, day, saved)
        rules = parse_robots(saved)
        delay = max([float(d) for d in (rules.crawl_delay("*"), rules.crawl_delay(ROBOTS_NAME)) if d],
                    default=0.0)
        if delay > MAX_CRAWL_DELAY:
            raise BadAddress(f"robots.txt on {host} asks for {delay:.0f} seconds between requests")
        self._gap[host] = max(self._gap.get(host, MIN_GAP), delay)
        self._rules[host] = rules
        return rules

    def _read_robots(self, employer: Employer, host: str) -> str:
        url = f"https://{host}/robots.txt"
        for _ in range(MAX_REDIRECTS + 1):
            reply = self._send(employer, host, url)
            if reply.status not in (301, 302, 303, 307, 308):
                break
            url = urljoin(url, _location(reply))
            if (urlsplit(url).hostname or "").casefold() != host or urlsplit(url).scheme != "https":
                raise BadAddress(f"robots.txt on {host} leads to another host")
        else:
            raise BadAddress(f"robots.txt on {host} keeps redirecting")
        if reply.status == 200:
            return reply.body.decode("utf-8-sig", errors="replace")
        if reply.status == 401 and host not in ROBOTS_401_IS_FINE:
            return "User-agent: *\nDisallow: /\n"
        return ""                         # 404 and the like: no rules


def _unzipped(reply: Response) -> bytes:
    """Compression isn't requested, but some servers send it anyway."""
    if reply.headers.get("content-encoding", "").lower() != "gzip":
        return reply.body
    try:
        worker = zlib.decompressobj(16 + zlib.MAX_WBITS)
        return worker.decompress(reply.body, MAX_BYTES + 1)
    except (zlib.error, gzip.BadGzipFile):
        raise BadAddress("the reply is damaged") from None


def check_robots(fetcher: Fetcher, employer: Employer) -> tuple[str, list[tuple[str, bool]]]:
    """For add-check: the robots.txt text, and whether each list address is allowed."""
    rules = fetcher._robots(employer, employer.host)
    day = f"{to_local(fetcher._now()):%Y-%m-%d}"
    text = fetcher._store.robots(employer.host, day) or ""
    return text, [(url, robots_allows(rules, url)) for _, url in employer.lists]
