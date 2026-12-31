"""The notice's subject and plain-text body. No network, no files.

Everything that came from a job site is cleaned again here.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime

from .clock import UTC, parse_stamp, show_date, show_time
from .config import AlarmConfig
from .filters import GLANCE, TITLE_MATCH
from .store import BULK, NEW, OPEN
from .text import clean

FILES = "(files)"                         # problems that belong to no employer
CONFIG = "(config)"
CHECKS = "(checks)"

_SHORT = {"stopped": "{} stopped", "unreachable": "{} not answering", "unreadable": "{} can't be read",
          "zero": "{} list looks broken", "shrunk": "{} list looks broken", "error": "{} failed",
          "config": "config file can't be read"}


@dataclass
class Status:
    total: int = 0
    checked: int = 0
    missed: list[tuple[str, str]] = field(default_factory=list)      # (employer, why)

    @property
    def line(self) -> str:
        return f"{self.checked} of {self.total} checked"


def _java_date(raw: str) -> dt.datetime:
    """"Wed Dec 16 02:01:00 UTC 2026", as on some SuccessFactors pages."""
    return dt.datetime.strptime(raw, "%a %b %d %H:%M:%S UTC %Y").replace(tzinfo=UTC)


def _short_date(raw: str) -> dt.datetime:
    """"16-Dec-2026", as on some Avature pages."""
    return dt.datetime.strptime(raw, "%d-%b-%Y")


def show_posted(raw: str, now: dt.datetime) -> str:
    """A date you can read. Relative ages are fixed to a date when first seen."""
    raw = clean(raw, 60)
    if not raw:
        return ""
    if re.fullmatch(r"\d{4}-\d\d-\d\d", raw):
        return raw
    age = re.fullmatch(r"(\d{1,3})\s*(d(?:ays?)?|w(?:eeks?)?)(?: ago)?", raw, re.I)
    if age:
        days = int(age.group(1)) * (7 if age.group(2)[0] in "wW" else 1)
        return f"about {show_date(now - dt.timedelta(days=days))}"
    if raw.casefold() == "new":
        return f"marked NEW on {show_date(now)}"
    for parse in (dt.datetime.fromisoformat, _java_date, _short_date, parsedate_to_datetime):
        try:
            moment = parse(raw)
        except (ValueError, TypeError, IndexError):
            continue
        return show_date(moment) if moment.tzinfo else f"{moment:%Y-%m-%d}"
    return raw


def _names(values, most: int = 3) -> str:
    unique = list(dict.fromkeys(values))
    text = ", ".join(unique[:most])
    return f"{text}, +{len(unique) - most} more" if len(unique) > most else text


def loud(problems, daily: bool) -> list:
    """Problems that belong in the subject: new ones, and at 4:00 PM every open one."""
    return [p for p in problems if not p["quiet"] and (daily or not p["reported"])]


def subject(roles, problems, status: Status, *, daily: bool) -> str:
    parts = []
    trouble = [_SHORT.get(p["kind"].split(":")[0], "{} problem").format(clean(p["employer"], 60))
               if p["employer"] != CONFIG else "config entry left out" for p in loud(problems, daily)]
    if trouble:
        parts.append(f"PROBLEM, {_names(trouble)}")
    new = [r["employer"] for r in roles if r["kind"] != OPEN]
    opened = [r["employer"] for r in roles if r["kind"] == OPEN]
    if new:
        parts.append(f"{len(new)} new ({_names(new)})")
    if opened:
        count = f"{len(opened)} role{'s' if len(opened) != 1 else ''}"
        parts.append(f"Open now, {count} ({_names(opened)})")
    return "Site alarm: " + ("; ".join(parts) or f"nothing new, {status.line}")


def body(roles, problems, status: Status, *, config: AlarmConfig | None) -> str:
    out: list[str] = []

    def section(title: str, lines: list[str]) -> None:
        if lines:
            out.extend(([""] if out else []) + [title.upper(), ""] + lines)

    for kind, prefix in ((NEW, ""), (OPEN, "Open now: ")):
        for group, title in ((TITLE_MATCH, "Title match"), (GLANCE, "Worth a glance")):
            chosen = [r for r in roles if r["kind"] == kind and _details(r).get("group") == group]
            section(prefix + title, _spaced(_role(r) for r in chosen))

    crowds: dict[str, int] = {}
    for role in roles:
        if role["kind"] == BULK:
            crowds[role["employer"]] = crowds.get(role["employer"], 0) + 1
    section("Too many to list", [
        f"{clean(name, 80)}: {count} new roles pass or might pass. It's probably an ID or format "
        f"change. See {_site(config, name)}" for name, count in crowds.items()])

    section("Problems", [
        f"- {'' if p['employer'].startswith('(') else clean(p['employer'], 80) + ': '}"
        f"{clean(p['message'], 600)}"
        + (f" (since {show_time(parse_stamp(p['since_utc']))})" if p["reported"] else "")
        for p in problems])

    lines = [f"{status.line}."]
    lines += [f"- Not checked: {clean(name, 80)} ({clean(why, 200)})" for name, why in status.missed]
    off = [e for e in config.employers if not e.enabled] if config else []
    lines += [f"- Switched off: {e.name}" + (f" ({clean(e.hold, 120)})" if e.hold else "") for e in off]
    section("Status", lines)
    return "\n".join(out) + "\n"


def _details(role) -> dict:
    value = role["details"]
    return json.loads(value) if isinstance(value, str) else value


def _site(config: AlarmConfig | None, name: str) -> str:
    employer = config.find(name) if config else None
    return (employer.site or employer.url) if employer else "the employer's site"


def _spaced(blocks) -> list[str]:
    lines: list[str] = []
    for block in blocks:
        lines += ([""] if lines else []) + block
    return lines


def _role(role) -> list[str]:
    details = _details(role)
    name, title = clean(role["employer"], 80), clean(details.get("title") or role["title"])
    link = clean(details.get("url"), 500)
    lines = [f"{name}: {title}",
             f"  Location: {clean(details.get('location'), 200) or 'not stated'}",
             f"  Posted: {clean(details.get('posted'), 60) or 'not stated'}",
             f"  Pay: {clean(details.get('pay'), 200) or 'not listed'}",
             f"  Link: {link if re.match(r'https?://[^ ]+$', link) else 'not available'}"]
    if details.get("same_title"):
        lines.append(f"  Note: Same title seen on {show_date(parse_stamp(details['same_title']))}.")
    lines += [f"  Note: {clean(note, 200)}" for note in details.get("notes", [])]
    return lines
