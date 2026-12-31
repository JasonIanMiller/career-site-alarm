"""The alarm's one config file: your mailbox, titles, towns, and employers. Read only.

The big job boards are on the never-contact list here in code, so editing the config
can't undo that. Your own additions to the list are in the config.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from urllib.parse import quote, urlsplit

from .filters import Rules
from .mail import MailSettings
from .places import read_place
from .readers import READERS
from .text import clean, company_key, has_phrase, words

FILE_NAME = "site_alarm.toml"


class ConfigError(ValueError):
    pass


# --- never contact ----------------------------------------------------------

_BOARD_NAMES = ("LinkedIn", "Indeed", "Glassdoor", "ZipRecruiter", "governmentjobs")
_BOARD_HOSTS = ("linkedin.com", "indeed.com", "glassdoor.com", "ziprecruiter.com",
                "governmentjobs.com", "api.smartrecruiters.com")
# Found anywhere in an address, so a hiring system's page for one of them is caught too.
_BOARDS_IN_ADDRESS = ("ziprecruiter", "governmentjobs")


def _squeezed(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.casefold())


@dataclass(frozen=True)
class NeverContact:
    """The job boards above, plus the names and addresses in your config."""
    names: tuple[str, ...] = ()
    addresses: tuple[str, ...] = ()

    def reason(self, name: str = "", url: str = "") -> str:
        """Why this employer or address is off limits, or ''."""
        padded = words(name)
        for banned in _BOARD_NAMES + self.names:
            if has_phrase(padded, banned):
                return f"{banned} is on the never-contact list"
        if url:
            host = (urlsplit(url).hostname or "").casefold().rstrip(".")
            hosts = _BOARD_HOSTS + tuple(a.casefold() for a in self.addresses if "." in a)
            for banned in hosts:
                if host == banned or host.endswith("." + banned):
                    return f"{banned} is on the never-contact list"
            squeezed = _squeezed(url)
            inside = _BOARDS_IN_ADDRESS + tuple(_squeezed(a) for a in self.addresses if "." not in a)
            for banned in inside:
                if banned and banned in squeezed:
                    return f"the address names an employer on the never-contact list ({banned})"
        return ""


# --- employers --------------------------------------------------------------

@dataclass(frozen=True)
class Employer:
    name: str
    reader: str
    url: str                              # may hold {words}, filled from searches
    site: str = ""                        # a page for people, linked in notices
    searches: tuple[str, ...] = ()
    enabled: bool = True
    hold: str = ""                        # why it's switched off
    approved: str = ""                    # when you read its robots.txt and terms
    title_groups: int = 2                 # 1 = "Title match" only
    read_pages: bool = True
    first_place_only: bool = False        # its list names only the first of a role's places
    page_hosts: tuple[str, ...] = ()      # other hosts its job pages may be read from
    gap_seconds: float = 5.0
    job_link: str = ""
    private: bool = False                 # dry runs show counts, not roles

    @property
    def lists(self) -> list[tuple[str, str]]:
        """(search words, address) for each list request."""
        if not self.searches:
            return [("", self.url)]
        return [(s, self.url.replace("{words}", quote(s))) for s in self.searches]

    @property
    def host(self) -> str:
        return (urlsplit(self.url).hostname or "").casefold()


@dataclass
class AlarmConfig:
    employers: list[Employer]
    rules: Rules
    never: NeverContact = NeverContact()
    problems: list[str] = field(default_factory=list)     # entries left out, and why

    @property
    def active(self) -> list[Employer]:
        return [e for e in self.employers if e.enabled]

    def find(self, name: str) -> Employer | None:
        wanted = company_key(name)
        return next((e for e in self.employers if company_key(e.name) == wanted), None)


# --- reading the file -------------------------------------------------------

def _toml(body: bytes) -> dict:
    try:
        return tomllib.loads(body.decode("utf-8-sig"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ConfigError(f"{FILE_NAME} has an error: {clean(exc, 150)}") from None


def _table(data: dict, name: str) -> dict:
    value = data.get(name, {})
    if not isinstance(value, dict):
        raise ConfigError(f"[{name}] must be a table")
    return value


def _text_list(value, what: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) and words(v).strip() for v in value):
        raise ConfigError(f"{what} must be a list of text")
    return tuple(value)


def _known(table: dict, name: str, allowed: tuple[str, ...]) -> None:
    for key in table:
        if key not in allowed:
            raise ConfigError(f"unknown setting '{clean(key, 40)}' in [{name}]")


def read_mail(body: bytes) -> MailSettings:
    """Only the [mail] table, so a mistake elsewhere in the file can still be reported by mail."""
    table = _table(_toml(body), "mail")
    _known(table, "mail", ("address", "server", "port", "credential"))
    values = {}
    for key in ("address", "server", "credential"):
        value = table.get(key)
        if not isinstance(value, str) or not value.strip() or clean(value) != value:
            raise ConfigError(f"mail.{key} is missing or isn't text")
        values[key] = value
    if not re.fullmatch(r"[^@\s<>,;]+@[^@\s<>,;]+", values["address"]):
        raise ConfigError("mail.address must be one email address")
    port = table.get("port", 993)
    if type(port) is not int or not 0 < port < 65536:
        raise ConfigError("mail.port must be a number, such as 993")
    return MailSettings(port=port, **values)


def read_never(body: bytes) -> NeverContact:
    table = _table(_toml(body), "never_contact")
    _known(table, "never_contact", ("names", "addresses"))
    return NeverContact(*(_text_list(table.get(key, []), f"never_contact.{key}")
                          for key in ("names", "addresses")))


def _read_rules(data: dict) -> Rules:
    titles, places = _table(data, "titles"), _table(data, "places")
    _known(titles, "titles", ("include", "exclude", "glance"))
    _known(places, "places", ("include",))
    lists = {key: _text_list(titles.get(key, []), f"titles.{key}")
             for key in ("include", "exclude", "glance")}
    if not lists["include"] and not lists["glance"]:
        raise ConfigError("[titles] has no titles to look for")
    towns = []
    for text in _text_list(places.get("include", []), "places.include"):
        place = read_place(text)
        if place is None:
            raise ConfigError(f"places.include has '{clean(text, 60)}'; write a US town like \"Springfield, IL\"")
        towns.append(place)
    return Rules(places=tuple(towns), **lists)


def read_config(body: bytes) -> AlarmConfig:
    """One bad employer is left out and reported. A file that can't be read raises."""
    data = _toml(body)
    read_mail(body)
    config = AlarmConfig(employers=[], rules=_read_rules(data), never=read_never(body))
    entries = data.get("employer")
    if not isinstance(entries, list) or not entries:
        raise ConfigError(f"{FILE_NAME} lists no employers")
    seen = set()
    for number, entry in enumerate(entries, 1):
        label = clean(entry.get("name"), 80) if isinstance(entry, dict) else ""
        try:
            employer = _employer(entry, config.never)
            if company_key(employer.name) in seen:
                raise ConfigError("it's listed twice")
            seen.add(company_key(employer.name))
            config.employers.append(employer)
        except ConfigError as exc:
            config.problems.append(f"{label or f'Employer {number}'} was left out: {exc}")
    return config


_FIELDS = {"name": str, "reader": str, "url": str, "site": str, "hold": str, "approved": str,
           "job_link": str, "enabled": bool, "read_pages": bool, "first_place_only": bool, "private": bool,
           "searches": tuple, "page_hosts": tuple, "title_groups": int, "gap_seconds": float}


def _employer(entry, never: NeverContact) -> Employer:
    if not isinstance(entry, dict):
        raise ConfigError("it isn't a table")
    values = {}
    for key, value in entry.items():
        kind = _FIELDS.get(key)
        if kind is None:
            raise ConfigError(f"unknown setting '{clean(key, 40)}'")
        if kind is tuple:
            value = _text_list(value, key)
        elif kind is float and type(value) in (int, float):
            value = float(value)
        elif type(value) is not kind:
            raise ConfigError(f"'{key}' has the wrong type")
        values[key] = value
    for key in ("name", "reader", "url"):
        if not values.get(key, "").strip():
            raise ConfigError(f"'{key}' is missing")
    employer = Employer(**values)
    if employer.reader not in READERS:
        raise ConfigError(f"unknown reader '{clean(employer.reader, 40)}'")
    if not employer.approved.strip():
        raise ConfigError("'approved' is empty: read its robots.txt and site terms first")
    if employer.title_groups not in (1, 2):
        raise ConfigError("'title_groups' must be 1 or 2")
    if not employer.gap_seconds >= 5:
        raise ConfigError("'gap_seconds' can't be under 5")
    if ("{words}" in employer.url) != bool(employer.searches):
        raise ConfigError("'searches' and {words} in the address go together")
    for address in [u for _, u in employer.lists] + ([employer.job_link] if employer.job_link else []):
        parts = urlsplit(address)
        if parts.scheme != "https" or not parts.hostname or "@" in parts.netloc:
            raise ConfigError("its addresses must start with https://")
    for address in [employer.url, employer.site, employer.job_link] \
            + [f"https://{h}/" for h in employer.page_hosts]:
        reason = never.reason(employer.name, address)
        if reason:
            raise ConfigError(reason)
    return employer
