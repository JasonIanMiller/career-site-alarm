"""One check, start to finish.

Each employer is read, judged, and saved on its own, so one failure can't stop the
others. The notice is then built from what the database says is still unsent.
"""

from __future__ import annotations

import datetime as dt
import json
import traceback
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from . import notice
from .clock import parse_stamp, show_time, stamp
from .config import FILE_NAME, AlarmConfig, ConfigError, Employer, read_config, read_mail
from .fetch import (BadAddress, Disallowed, Fetcher, HostSkipped, Refused, Unreachable,
                    mentions_human_check)
from .filters import FAIL, FIRST_PLACE, UNKNOWN, Location, locate_after_page, locate_job, title_group
from .jobpage import place_from_address, read_greenhouse, read_page
from .mail import MailError, MailSettings, build_message
from .paths import Paths, read_once
from .readers import READERS, Job, ParseError, ReadContext
from .schedule import is_daily, latest_slot, missed_daily
from .store import BULK, NEW, OPEN, Store
from .text import clean, has_phrase, words

CROWD = 20                                # more new roles than this at one employer: count and link
SMALL_LIST = 10                           # lists this short may drop to zero
COMMAND = Path(__file__).resolve().parent.parent / "alarm.cmd"
PAGE_FAILURES = 3                         # in a row: leave its other job pages for the next check

# These lists take the title from an address, so the job page's own title reads better.
_SLUG_TITLES = {"avature", "radancy", "successfactors", "workday", "career_pages"}


@dataclass
class Services:
    """Everything that touches the outside, so tests can replace it."""
    paths: Paths
    get: Callable
    deliver: Callable                     # (message, mail settings)
    now: Callable
    monotonic: Callable
    sleep: Callable
    echo: Callable = lambda line="": None

    def log(self, line: str) -> None:
        self.paths.log(f"{stamp(self.now())} {clean(line, 400)}")


def mail_settings(paths: Paths) -> MailSettings:
    """From the config or, if it can't be read, the last ones that could. Otherwise a broken
    config could never be reported. The password is in neither."""
    try:
        settings = read_mail(read_once(paths.config))
    except (OSError, ConfigError) as exc:
        try:
            return MailSettings(**json.loads(read_once(paths.last_mail)))
        except (OSError, ValueError, TypeError):
            why = str(exc) if isinstance(exc, ConfigError) else type(exc).__name__
            raise MailError(f"there are no mailbox settings ({why})") from None
    saved = json.dumps(asdict(settings))
    if not paths.last_mail.exists() or read_once(paths.last_mail).decode("utf-8", "replace") != saved:
        paths.save(paths.last_mail.name, saved)
    return settings


def send(services: Services, subject: str, text: str) -> None:
    settings = mail_settings(services.paths)
    services.deliver(build_message(subject, text, services.now(), settings.address), settings)


@dataclass
class ListRead:
    jobs: list[Job]
    error: Exception | None = None        # one search failed, others worked
    searches: list[tuple[str, list[Job]]] = field(default_factory=list)


@dataclass
class Choice:
    job: Job
    group: int
    where: Location
    notes: list[str] = field(default_factory=list)
    pay: str = ""
    posted: str = ""
    title: str = ""


class Check:
    def __init__(self, services: Services, store: Store, *, slot: dt.datetime | None = None,
                 dry: bool = False, lists_only: bool = False, show_all: bool = False):
        self.s, self.store, self.slot = services, store, slot
        self.dry, self.lists_only, self.show_all = dry, lists_only, show_all
        self.daily = slot is not None and is_daily(slot)
        self.status = notice.Status()
        self.fetcher = Fetcher(store, get=services.get, now=services.now,
                               monotonic=services.monotonic, sleep=services.sleep, log=services.log)
        self.config: AlarmConfig | None = None
        self.pages_needed: Counter = Counter()

    @property
    def at(self) -> str:
        return stamp(self.s.now())

    # -- the whole check --

    def run(self) -> bool:
        """Returns False only if a notice was due and couldn't be delivered."""
        check_id = self.store.start_check(stamp(self.slot) if self.slot else None, self.at)
        self._note_missed_checks()
        if self._load():
            self.status.total = len(self.config.active)
            stopped = self.store.stopped()
            self.store.drop_problems_of_others({e.name for e in self.config.active})
            for employer in self.config.active:
                self._one_employer(employer, stopped)
        delivered = self._send_notice()
        self.store.finish_check(check_id, self.at, self.status.checked, self.status.total,
                                self.fetcher.requests, "" if delivered else "notice not delivered")
        self.s.log(f"check done: {self.status.line}, {self.fetcher.requests} requests")
        return delivered

    def _note_missed_checks(self) -> None:
        if self.slot is None:
            return
        if self.s.now() - self.slot > dt.timedelta(hours=1):
            self.store.add_problem(notice.CHECKS, "late", f"The check due {show_time(self.slot)} ran late, "
                                   f"at {show_time(self.s.now())}.", self.at, once=True, quiet=True)
        last = self.store.last_finished_slot()
        if last is None:
            return
        for missed in missed_daily(parse_stamp(last), self.slot):
            self.store.add_problem(notice.CHECKS, f"missed:{stamp(missed)}",
                                   f"The 4:00 PM check on {show_time(missed)[:14]} never ran.",
                                   self.at, once=True, quiet=True)

    def _load(self) -> bool:
        """The config. Without it, nothing is read from any site."""
        try:
            self.config = read_config(read_once(self.s.paths.config))
        except (OSError, ConfigError) as exc:
            why = str(exc) if isinstance(exc, ConfigError) else type(exc).__name__
            self.store.add_problem(notice.FILES, "config", f"{FILE_NAME} can't be read, so no employer was "
                                   f"checked ({clean(why, 200)}).", self.at)
            return False
        self.store.settle_problems(notice.FILES, ())
        self.fetcher.never = self.config.never
        entries = {f"entry:{text}": text for text in self.config.problems}
        for kind, text in entries.items():
            self.store.add_problem(notice.CONFIG, kind, text, self.at)
        self.store.settle_problems(notice.CONFIG, entries)
        return True

    # -- one employer --

    def _one_employer(self, employer: Employer, stopped: dict) -> None:
        name = employer.name
        if name in stopped:
            self.store.add_problem(name, "stopped", self._stop_message(name, stopped[name]["reason"]),
                                   stopped[name]["since_utc"])
            self.status.missed.append((name, "stopped until you clear it"))
            return
        still_open: set[str] = set()
        try:
            self._read_employer(employer, still_open)
            if not still_open:
                self.status.checked += 1
        except (Refused, Disallowed) as exc:
            self._stop(employer, str(exc))
            still_open.add("stopped")
        except HostSkipped as exc:
            self.status.missed.append((name, f"skipped this check: {exc}"))
            return                        # nothing was learned, so nothing is settled
        except Unreachable as exc:
            count = self.store.add_failure(name)
            self.status.missed.append((name, f"{exc}; it will be tried again at the next check"))
            if count >= 2:
                self.store.add_problem(name, "unreachable", f"No answer {count} checks in a row ({exc}). "
                                       "Nothing to do unless it continues.", self.at)
                still_open.add("unreachable")
        except (ParseError, BadAddress) as exc:
            self._report(employer, still_open, "unreadable", "Its job list can't be read: "
                         f"{exc}. The site may have changed. Saved jobs are kept.")
        except Exception as exc:
            self.s.log(f"{name}: unexpected {type(exc).__name__}")
            for line in traceback.format_exc().splitlines()[-6:-1]:
                self.s.log(f"  {line}")
            self._report(employer, still_open, "error", "The script failed on this employer "
                         f"({type(exc).__name__}). Details are in the log.")
        self.store.settle_problems(name, still_open)

    def _report(self, employer, still_open: set, kind: str, message: str, **kwargs) -> None:
        self.store.add_problem(employer.name, kind, message, self.at, **kwargs)
        still_open.add(kind)
        self.status.missed.append((employer.name, message.split(". ")[0].rstrip(".")))

    @staticmethod
    def _stop_message(name: str, why: str) -> str:
        return (f"Stopped: {why}. Nothing more will be read until you clear it. To clear it, run in "
                f"PowerShell: & \"{COMMAND}\" clear \"{name}\"")

    def _stop(self, employer: Employer, why: str) -> None:
        self.store.stop(employer.name, why, self._stop_message(employer.name, why), self.at)
        self.status.missed.append((employer.name, f"stopped: {why}"))
        self.s.log(f"{employer.name}: STOPPED, {why}")

    def _read_employer(self, employer: Employer, still_open: set) -> None:
        name, at = employer.name, self.at
        read = self._read_lists(employer)
        info = self.store.employer(name)
        first = info is None or info["first_read_utc"] is None
        count = len(read.jobs)
        self.s.log(f"{name}: {count} jobs")

        if read.error is None and self._looks_broken(employer, info, count, still_open):
            return
        known = self.store.known_ids(name)
        fresh = [job for job in read.jobs if job.job_id not in known]
        if not first:
            for words_, jobs in read.searches:
                if len(jobs) >= 10 and all(job.job_id not in known for job in jobs):
                    self.store.add_problem(name, f"full:{words_}", f"All {len(jobs)} jobs on the first page "
                                           f"for \"{words_}\" are new, so {name} may have posted more than "
                                           "the page shows.", at, once=True, quiet=True)
        choices, unmatched, held, refusal = self._judge(employer, fresh, first)
        crowd = not first and len(choices) > CROWD
        kind = OPEN if first else BULK if crowd else NEW

        earlier = {} if first else {c.job.job_id: self.store.last_seen_title(name, c.job.title)
                                    for c in choices}
        with self.store.together():
            for choice in choices:
                job = choice.job
                self.store.add_job(name, job.job_id, job.title, at, state="pending", kind=kind, details={
                    "group": choice.group, "title": choice.title or job.title, "url": job.url,
                    "location": choice.where.show, "pay": choice.pay, "notes": choice.notes,
                    "posted": notice.show_posted(choice.posted, self.s.now()), "same_title": earlier.get(job.job_id)})
            for job in unmatched:
                self.store.add_job(name, job.job_id, job.title, at)
            if read.error is None:
                changed = self.store.save_read(name, at, count, [job.job_id for job in read.jobs])
                if not held:
                    self.store.finish_first_read(name, at)
        if read.error is None and changed:
            self.s.log(f"{name}: list changed, {len(fresh)} new IDs")
        if held:
            self.store.add_problem(name, "held", f"New roles left out of this notice: {len(held)}. Their "
                                   "location couldn't be checked, so they'll be looked at again.", at,
                                   once=True, quiet=True)
        if self.dry:
            self._describe(employer, read.jobs, fresh, choices, first)
        if refusal:
            raise refusal
        if read.error:
            raise read.error

    def _read_lists(self, employer: Employer) -> ListRead:
        context = dict(job_link=employer.job_link, places=self.config.rules.places)
        jobs: dict[str, Job] = {}
        searches, error = [], None
        for search, url in employer.lists:
            try:
                body = self.fetcher.fetch(employer, url)
                try:
                    found = READERS[employer.reader](body, ReadContext(list_url=url, **context))
                except ParseError:
                    if mentions_human_check(body):
                        raise self.fetcher.refuse(employer) from None
                    raise
                if not found and mentions_human_check(body):
                    raise self.fetcher.refuse(employer)
            except (Refused, Disallowed) as exc:
                error = exc               # keep what the earlier searches found, ask for nothing more
                break
            except (Unreachable, ParseError, BadAddress, HostSkipped) as exc:
                error = error or exc
                continue
            if search:
                searches.append((search, found))
            for job in found:
                jobs.setdefault(job.job_id, job)
        if error and not jobs:
            raise error
        return ListRead(list(jobs.values()), error, searches)

    def _looks_broken(self, employer: Employer, info, count: int, still_open: set) -> bool:
        """Zero jobs, or fewer than half the last count."""
        last = info["last_count"] if info else None
        nonzero = (info["last_nonzero"] if info else None) or 0
        if count == 0:
            if 0 < nonzero <= SMALL_LIST:
                if last:
                    self.store.add_problem(employer.name, "empty", f"Its list went from {last} to no jobs. "
                                           "That can be normal for a short list.", self.at, once=True, quiet=True)
                return False
            self.store.save_read(employer.name, self.at, 0)
            before = f"dropped from {nonzero} jobs to none" if nonzero else "is empty"
            self._report(employer, still_open, "zero", f"Its list {before}, which looks broken. "
                         "Nothing from it was used. Check the site if this continues.")
            return True
        base = last or nonzero
        if base > SMALL_LIST and count * 2 < base:
            self.store.save_read(employer.name, self.at, count)
            self._report(employer, still_open, "shrunk", f"Its list dropped from {base} jobs to {count}, "
                         "which looks broken. Nothing from this read was used. If the next read is "
                         "about the same size, it will be treated as real.", once=True)
            return True
        return False

    # -- which new jobs count --

    def _judge(self, employer: Employer, fresh: list[Job], first: bool):
        rules = self.config.rules
        choices: list[Choice] = []
        unmatched: list[Job] = []
        for job in fresh:
            group = title_group(job.title, rules, groups=employer.title_groups)
            where = locate_job(job, rules) if group else None
            if group and where.why == "elsewhere" and employer.read_pages and employer.first_place_only:
                where = Location(UNKNOWN, where.show, FIRST_PLACE)
            if not group or where.status == FAIL:
                unmatched.append(job)
            else:
                title = job.title.title() if job.title.islower() else job.title
                choices.append(Choice(job, group, where, pay=job.pay, posted=job.posted, title=title))
        if not first and len(choices) > CROWD:
            return choices, unmatched, [], None
        kept, held, refusal, failures, closed = [], [], None, 0, False
        for choice in choices:
            job, unknown, facts, why = choice.job, choice.where.status == UNKNOWN, None, ""
            wanted = employer.read_pages and job.page_url and (
                unknown or not choice.pay or not choice.posted)
            if wanted and self._other_host(employer, job):
                wanted, why = False, "it's on another site"
            if wanted and self.lists_only:
                self.pages_needed[employer.name] += 1
            elif wanted and not closed:
                try:
                    body = self.fetcher.fetch(employer, job.page_url)
                    facts = read_greenhouse(body) if employer.reader == "greenhouse" else read_page(body)
                    failures = 0
                    if employer.reader == "successfactors":
                        self._place_from_address(job, facts)
                except (Refused, HostSkipped) as exc:
                    refusal = exc if isinstance(exc, Refused) else refusal
                    closed = True
                except (Unreachable, BadAddress) as exc:
                    why, failures = str(exc), failures + 1
                    closed = failures >= PAGE_FAILURES
                except Disallowed as exc:
                    why = str(exc)
            if closed and unknown and facts is None:
                held.append(job)          # not saved, so it's new again at the next good read
                continue
            if unknown:
                choice.where = locate_after_page(job, choice.where, facts, rules)
                if choice.where.status == FAIL:
                    unmatched.append(job)
                    continue
                if why:
                    choice.notes.append(f"Its job page couldn't be read ({why}).")
            if facts:
                choice.pay = choice.pay or facts.pay
                choice.posted = choice.posted or facts.posted
                if employer.reader in _SLUG_TITLES and facts.title:
                    choice.title = facts.title
            kept.append(choice)
        return kept, unmatched, held, refusal

    def _place_from_address(self, job: Job, facts) -> None:
        """Only when the page names no place, and never for an address that names one of your
        towns: that role stays in the notice as "Location not stated"."""
        if facts.locations or facts.remote:
            return
        if any(has_phrase(words(job.title), place.city) for place in self.config.rules.places):
            return
        place = place_from_address(job.title, facts.title)
        if place:
            facts.locations = [place]

    @staticmethod
    def _other_host(employer: Employer, job: Job) -> bool:
        host = (urlsplit(job.page_url).hostname or "").casefold()
        return host != employer.host and host not in employer.page_hosts

    # -- the notice --

    def _send_notice(self) -> bool:
        roles, problems = self.store.pending(), self.store.problems()
        hidden = []
        if self.dry and not self.show_all and self.config:
            private = {e.name for e in self.config.employers if e.private}
            hidden = [r for r in roles if r["employer"] in private]
            roles = [r for r in roles if r["employer"] not in private]
        subject = notice.subject(roles, problems, self.status, daily=self.daily)
        text = notice.body(roles, problems, self.status, config=self.config)
        due = self.daily or bool(roles) or bool(notice.loud(problems, False))
        if self.dry:
            self._show_dry(subject, text, due, hidden)
            return True
        if not due:
            return True
        try:
            send(self.s, subject, text)
        except MailError as exc:
            self.store.notice_failed(self.at, subject, str(exc))
            self.store.add_problem(notice.CHECKS, "mail", f"The notice from {show_time(self.s.now())} couldn't "
                                   f"be delivered ({exc}). Its content is included here.", self.at,
                                   once=True, quiet=True)
            self.s.log(f"notice NOT delivered: {exc}")
            return False
        self.store.notice_sent(self.at, subject, roles, problems)
        self.s.log(f"notice delivered: {subject}")
        return True

    # -- dry runs --

    def _describe(self, employer, jobs, fresh, choices, first) -> None:
        if employer.private and not self.show_all:
            self.s.echo(f"{employer.name}: {len(jobs)} jobs, {len(choices)} pass (roles hidden)")
            return
        line = f"{employer.name}: {len(jobs)} jobs, {len(fresh)} new, {len(choices)} pass"
        self.s.echo(line + (" (first read)" if first else ""))
        rules, passed = self.config.rules, {choice.job.job_id for choice in choices}
        for job in fresh:
            near = any(has_phrase(words(text), place.city) for text in job.locations for place in rules.places)
            if near and job.job_id not in passed \
                    and title_group(job.title, rules, groups=employer.title_groups):
                self.s.echo(f"  near miss: {clean(job.title, 100)} | {clean('; '.join(job.locations), 100)}")

    def _show_dry(self, subject: str, text: str, due: bool, hidden) -> None:
        echo = self.s.echo
        echo("")
        if self.lists_only:
            total = sum(self.pages_needed.values())
            echo(f"LISTS ONLY. No job page was opened. A full run would open up to {total}:")
            for name, count in self.pages_needed.most_common():
                echo(f"  {name}: {count}")
            for name, why in self.status.missed:
                echo(f"  Not checked: {clean(name, 80)} ({clean(why, 200)})")
            echo(f"Requests made: {self.fetcher.requests}. {self.status.line}.")
            return
        echo("DRY RUN. Nothing was sent. " + ("A real run would send:" if due else
                                             "A real run at this time would send nothing. The text:"))
        if hidden:
            for name, count in Counter(r["employer"] for r in hidden).items():
                echo(f"({name}: {count} roles hidden. Use --show-all to see them.)")
        echo("")
        echo(f"Subject: {subject}")
        echo("")
        echo(text)
        echo(f"Requests made: {self.fetcher.requests}.")


def scheduled_slot(store: Store, now: dt.datetime) -> dt.datetime | None:
    """The check time to run for, or None if it's already done. However many checks were
    missed, this gives one: the latest."""
    slot = latest_slot(now)
    return None if store.slot_done(stamp(slot)) else slot
