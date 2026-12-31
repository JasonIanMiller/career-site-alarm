"""The alarm's memory: one SQLite file in the local data folder. Times are UTC.

A role moves from "pending" to "sent" only after the mailbox accepts a notice that
holds it, so a failed delivery or a crash can't lose one.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager

from .paths import Paths
from .text import words

_SCHEMA = """
CREATE TABLE IF NOT EXISTS employers (
    name TEXT PRIMARY KEY, first_read_utc TEXT, last_read_utc TEXT,
    last_count INTEGER, last_nonzero INTEGER, list_hash TEXT, list_changed_utc TEXT,
    failures INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS jobs (
    employer TEXT NOT NULL, job_id TEXT NOT NULL, title TEXT NOT NULL, title_key TEXT NOT NULL,
    first_seen_utc TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('seen', 'pending', 'sent')),
    kind TEXT NOT NULL DEFAULT '', details TEXT NOT NULL DEFAULT '{}', sent_utc TEXT,
    PRIMARY KEY (employer, job_id));
CREATE INDEX IF NOT EXISTS jobs_by_title ON jobs (employer, title_key);
CREATE INDEX IF NOT EXISTS jobs_by_state ON jobs (state);
CREATE TABLE IF NOT EXISTS stops (
    employer TEXT PRIMARY KEY, reason TEXT NOT NULL, since_utc TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS problems (
    employer TEXT NOT NULL, kind TEXT NOT NULL, message TEXT NOT NULL, since_utc TEXT NOT NULL,
    once INTEGER NOT NULL, quiet INTEGER NOT NULL, reported INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (employer, kind));
CREATE TABLE IF NOT EXISTS robots (
    host TEXT NOT NULL, day TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY (host, day));
CREATE TABLE IF NOT EXISTS checks (
    id INTEGER PRIMARY KEY, slot_utc TEXT, started_utc TEXT NOT NULL, finished_utc TEXT,
    checked INTEGER, total INTEGER, requests INTEGER, note TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS notices (
    id INTEGER PRIMARY KEY, at_utc TEXT NOT NULL, subject TEXT NOT NULL, ok INTEGER NOT NULL,
    error TEXT NOT NULL DEFAULT '', new_roles INTEGER NOT NULL, open_roles INTEGER NOT NULL);
"""

NEW, OPEN, BULK = "new", "open", "bulk"   # kinds of pending role


class Store:
    def __init__(self, paths: Paths, *, dry: bool = False):
        """dry: work on a copy in memory. Only refusals and robots.txt copies reach the
        file, so a refused employer stays stopped after a dry run."""
        self._disk = Store(paths) if dry else None
        target = ":memory:" if dry else str(paths.writable(paths.database.name))
        self.db = sqlite3.connect(target, timeout=15, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        if self._disk:
            self._disk.db.backup(self.db)
        else:
            self.db.executescript(_SCHEMA)

    def close(self) -> None:
        if self._disk:
            self._disk.close()
        self.db.close()

    @contextmanager
    def together(self):
        """All of it is saved, or none of it."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    # -- robots.txt copies --

    def robots(self, host: str, day: str) -> str | None:
        row = self.db.execute("SELECT body FROM robots WHERE host=? AND day=?", (host, day)).fetchone()
        return row["body"] if row else None

    def save_robots(self, host: str, day: str, body: str) -> None:
        self.db.execute("DELETE FROM robots WHERE host=?", (host,))
        self.db.execute("INSERT INTO robots VALUES (?,?,?)", (host, day, body))
        if self._disk:
            self._disk.save_robots(host, day, body)

    # -- stops --

    def stopped(self) -> dict[str, sqlite3.Row]:
        return {r["employer"]: r for r in self.db.execute("SELECT * FROM stops ORDER BY since_utc")}

    def stop(self, employer: str, reason: str, message: str, at: str) -> None:
        with self.together():
            self.db.execute("INSERT OR IGNORE INTO stops VALUES (?,?,?)", (employer, reason, at))
            self.add_problem(employer, "stopped", message, at)
        if self._disk:
            self._disk.stop(employer, reason, message, at)

    def clear(self, employer: str) -> bool:
        with self.together():
            found = self.db.execute("DELETE FROM stops WHERE employer=?", (employer,)).rowcount > 0
            self.db.execute("DELETE FROM problems WHERE employer=? AND kind='stopped'", (employer,))
        return found

    # -- employers and their lists --

    def employer(self, name: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM employers WHERE name=?", (name,)).fetchone()

    def known_ids(self, name: str) -> set[str]:
        return {r["job_id"] for r in self.db.execute("SELECT job_id FROM jobs WHERE employer=?", (name,))}

    def last_seen_title(self, name: str, title: str) -> str | None:
        row = self.db.execute("SELECT MAX(first_seen_utc) AS at FROM jobs WHERE employer=? AND title_key=?",
                              (name, words(title))).fetchone()
        return row["at"]

    def save_read(self, name: str, at: str, count: int, ids=None) -> bool:
        """Record a read. With IDs, also say whether the list changed since the last one."""
        self.db.execute("INSERT OR IGNORE INTO employers (name) VALUES (?)", (name,))
        self.db.execute("UPDATE employers SET last_read_utc=?, last_count=?, failures=0, "
                        "last_nonzero=CASE WHEN ? > 0 THEN ? ELSE last_nonzero END WHERE name=?",
                        (at, count, count, count, name))
        if ids is None:
            return False
        digest = hashlib.sha256("\n".join(sorted(ids)).encode()).hexdigest()
        before = self.employer(name)["list_hash"]
        if digest == before:
            return False
        self.db.execute("UPDATE employers SET list_hash=?, list_changed_utc=? WHERE name=?",
                        (digest, at, name))
        return before is not None

    def finish_first_read(self, name: str, at: str) -> None:
        self.db.execute("UPDATE employers SET first_read_utc=COALESCE(first_read_utc, ?) WHERE name=?",
                        (at, name))

    def add_failure(self, name: str) -> int:
        self.db.execute("INSERT OR IGNORE INTO employers (name) VALUES (?)", (name,))
        self.db.execute("UPDATE employers SET failures=failures+1 WHERE name=?", (name,))
        return self.employer(name)["failures"]

    # -- jobs --

    def add_job(self, employer: str, job_id: str, title: str, at: str, *, state: str = "seen",
                kind: str = "", details: dict | None = None) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO jobs (employer, job_id, title, title_key, first_seen_utc, state, kind, details) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (employer, job_id, title, words(title), at, state, kind, json.dumps(details or {})))

    def pending(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM jobs WHERE state='pending' "
                               "ORDER BY first_seen_utc, employer, rowid").fetchall()

    # -- problems --

    def add_problem(self, employer: str, kind: str, message: str, at: str, *,
                    once: bool = False, quiet: bool = False) -> None:
        """An open problem keeps its first date. once: gone after it's reported.
        quiet: goes in the next notice but doesn't cause one."""
        self.db.execute(
            "INSERT INTO problems (employer, kind, message, since_utc, once, quiet) VALUES (?,?,?,?,?,?) "
            "ON CONFLICT (employer, kind) DO UPDATE SET message=excluded.message, once=excluded.once, "
            "quiet=excluded.quiet",
            (employer, kind, message, at, int(once), int(quiet)))

    def settle_problems(self, employer: str, still_open) -> None:
        """Drop an employer's problems that this check didn't see again. One that was
        never reported, because the mail failed, stays until it has been."""
        for row in self.problems():
            if row["employer"] == employer and row["kind"] not in still_open and not row["once"]:
                if row["reported"]:
                    self.db.execute("DELETE FROM problems WHERE employer=? AND kind=?",
                                    (employer, row["kind"]))
                else:
                    self.db.execute("UPDATE problems SET once=1, message=message || ? "
                                    "WHERE employer=? AND kind=?",
                                    (" It has worked since.", employer, row["kind"]))

    def drop_problems_of_others(self, names: set[str]) -> None:
        """An employer that was removed or switched off has no open problems. Names in
        parentheses aren't employers."""
        for row in self.problems():
            if row["employer"] not in names and not row["employer"].startswith("("):
                self.db.execute("DELETE FROM problems WHERE employer=? AND kind=?",
                                (row["employer"], row["kind"]))

    def problems(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM problems ORDER BY since_utc, rowid").fetchall()

    # -- checks and notices --

    def start_check(self, slot: str | None, at: str) -> int:
        return self.db.execute("INSERT INTO checks (slot_utc, started_utc) VALUES (?,?)",
                               (slot, at)).lastrowid

    def finish_check(self, check: int, at: str, checked: int, total: int, requests: int, note: str) -> None:
        self.db.execute("UPDATE checks SET finished_utc=?, checked=?, total=?, requests=?, note=? WHERE id=?",
                        (at, checked, total, requests, note, check))

    def slot_done(self, slot: str) -> bool:
        return self.db.execute("SELECT 1 FROM checks WHERE slot_utc=? AND finished_utc IS NOT NULL",
                               (slot,)).fetchone() is not None

    def last_finished_slot(self) -> str | None:
        return self.db.execute("SELECT MAX(slot_utc) AS s FROM checks "
                               "WHERE finished_utc IS NOT NULL").fetchone()["s"]

    def checks(self, limit: int = 6) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM checks ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    def notice_sent(self, at: str, subject: str, roles, problems) -> None:
        """The mailbox accepted the notice: only now are its roles and problems done."""
        with self.together():
            for row in roles:
                self.db.execute("UPDATE jobs SET state='sent', sent_utc=? WHERE employer=? AND job_id=?",
                                (at, row["employer"], row["job_id"]))
            for row in problems:
                key = (row["employer"], row["kind"])
                if row["once"]:
                    self.db.execute("DELETE FROM problems WHERE employer=? AND kind=?", key)
                else:
                    self.db.execute("UPDATE problems SET reported=1 WHERE employer=? AND kind=?", key)
            opened = sum(1 for row in roles if row["kind"] == OPEN)
            self.db.execute("INSERT INTO notices (at_utc, subject, ok, new_roles, open_roles) VALUES (?,?,1,?,?)",
                            (at, subject, len(roles) - opened, opened))

    def notice_failed(self, at: str, subject: str, error: str) -> None:
        self.db.execute("INSERT INTO notices (at_utc, subject, ok, error, new_roles, open_roles) "
                        "VALUES (?,?,0,?,0,0)", (at, subject, error))

    def last_notice(self) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM notices ORDER BY id DESC LIMIT 1").fetchone()
