"""Commands: run, status, clear, add-check, send-test. See alarm.cmd --help."""

from __future__ import annotations

import argparse
import datetime as dt
import sys
import time
import traceback
from dataclasses import replace
from pathlib import Path

from .check import Check, Services, scheduled_slot, send
from .clock import UTC, parse_stamp, show_time
from .config import FILE_NAME, ConfigError, Employer, NeverContact, read_config, read_never
from .fetch import FetchError, Fetcher, check_robots, network_get
from .mail import Inbox, MailError
from .paths import InstanceLock, Paths, read_once
from .store import Store
from .text import clean


def _echo(line: str = "") -> None:
    if sys.stdout is not None:                # pythonw has no console
        print(line)


def real_services(paths: Paths) -> Services:
    return Services(paths=paths, get=network_get,
                    deliver=lambda message, settings: Inbox(settings).deliver(message),
                    now=lambda: dt.datetime.now(UTC), monotonic=time.monotonic,
                    sleep=time.sleep, echo=_echo)


# --- commands ---------------------------------------------------------------

def run(services: Services, args) -> int:
    try:
        store = Store(services.paths, dry=args.dry)
        try:
            slot = None
            if args.scheduled:
                slot = scheduled_slot(store, services.now())
                if slot is None:
                    services.log("this check already ran; nothing to do")
                    return 0
            check = Check(services, store, slot=slot, dry=args.dry, lists_only=args.lists_only,
                          show_all=args.show_all)
            delivered = check.run()
            if not args.dry:
                last = store.last_notice()
                services.echo(f"{check.status.line}.")
                services.echo("The notice couldn't be delivered. It will be carried over." if not delivered
                              else f"Last notice: {last['subject']}" if last else "No notice was due.")
            return 0 if delivered else 1
        finally:
            store.close()
    except Exception as exc:
        _crashed(services, args, exc)
        return 1


def _crashed(services: Services, args, exc: Exception) -> None:
    """Under the scheduler nobody sees an error, so log it and try to say so by mail."""
    try:
        services.log(f"CRASHED: {type(exc).__name__}")
        for line in traceback.format_exc().splitlines()[1:-1]:
            services.log(f"  {line}")
    except OSError:
        pass
    services.echo(f"The alarm crashed: {type(exc).__name__}. Details are in the log.")
    if args.dry:
        return
    text = (f"The alarm crashed at {show_time(services.now())} ({type(exc).__name__}). This check may be "
            "incomplete. Roles that weren't sent will be in the next notice.\n\nDetails are in "
            f"{services.paths.data / 'logs' / 'alarm.log'}\n")
    try:
        send(services, "Site alarm: PROBLEM, the alarm crashed", text)
    except Exception:                         # already logged; there is no one else to tell
        pass


def status(services: Services, args) -> int:
    echo = services.echo
    if not services.paths.database.exists():
        echo("The alarm has never run.")
        return 0
    store = Store(services.paths)
    try:
        echo("Recent checks:")
        for row in store.checks():
            when = show_time(parse_stamp(row["slot_utc"] or row["started_utc"]))
            result = f"{row['checked']} of {row['total']} checked, {row['requests']} requests" \
                if row["finished_utc"] else "did not finish"
            echo(f"  {when}: {result}" + ("" if row["slot_utc"] else " (by hand)")
                 + (f", {row['note']}" if row["note"] else ""))
        last = store.last_notice()
        if last:
            echo(f"Last notice: {show_time(parse_stamp(last['at_utc']))}, "
                 + ("delivered" if last["ok"] else f"FAILED ({last['error']})") + f": {last['subject']}")
        echo(f"Roles waiting to be sent: {len(store.pending())}")
        stopped = store.stopped()
        echo(f"Stopped employers: {len(stopped)}")
        for name, row in stopped.items():
            echo(f"  {name}: {row['reason']}, since {show_time(parse_stamp(row['since_utc']))}")
        problems = [p for p in store.problems() if p["kind"] != "stopped"]
        echo(f"Other problems: {len(problems)}")
        for row in problems:
            echo(f"  {row['employer']}: {row['message']}")
        echo("Lists:")
        for row in store.db.execute("SELECT * FROM employers ORDER BY name"):
            changed = show_time(parse_stamp(row["list_changed_utc"])) if row["list_changed_utc"] else "never read"
            echo(f"  {row['name']}: {row['last_count'] if row['last_count'] is not None else '?'} jobs, "
                 f"list last changed {changed}")
    finally:
        store.close()
    return 0


def clear(services: Services, args) -> int:
    store = Store(services.paths)
    try:
        names = {name.casefold(): name for name in store.stopped()}
        name = names.get(args.employer.casefold())
        if name is None:
            services.echo(f"{args.employer} isn't stopped."
                          + (f" Stopped now: {', '.join(names.values())}" if names else ""))
            return 1
        store.clear(name)
        services.log(f"{name}: cleared by hand")
        services.echo(f"{name} is cleared. It will be read again at the next check.")
        return 0
    finally:
        store.close()


def add_check(services: Services, args) -> int:
    """Show an employer's robots.txt. One request (none if it was read today)."""
    employer, never = None, NeverContact()
    try:
        body = read_once(services.paths.config)
        never = read_never(body)              # your list counts here too, even if the rest has a mistake
    except FileNotFoundError:
        body = None
    except (OSError, ConfigError) as exc:
        services.echo(f"Not contacted: {FILE_NAME} can't be read, and it holds your never-contact list "
                      f"({exc}).")
        return 1
    if args.address:
        if not args.address.startswith("https://"):
            services.echo("The address must start with https://")
            return 1
        employer = Employer(args.employer, "greenhouse", args.address)
    elif body is not None:
        try:
            employer = read_config(body).find(args.employer)
        except ConfigError as exc:
            services.echo(f"The config can't be read: {exc}")
    if employer is None:
        services.echo("That employer isn't in the config. Give its list address too: "
                      'add-check "Name" https://...')
        return 1
    reason = never.reason(employer.name, employer.url)
    if reason:
        services.echo(f"Not contacted: {reason}.")
        return 1
    store = Store(services.paths)
    try:
        if employer.name in store.stopped():
            services.echo(f"Not contacted: {employer.name} is stopped.")
            return 1
        fetcher = Fetcher(store, get=services.get, now=services.now, monotonic=services.monotonic,
                          sleep=services.sleep, log=services.log, never=never)
        try:
            text, results = check_robots(fetcher, employer)
        except FetchError as exc:
            services.echo(f"robots.txt couldn't be read: {exc}. Don't add this employer yet.")
            return 1
    finally:
        store.close()
    services.echo(f"robots.txt on {employer.host}:")
    for line in (text.splitlines() or ["(none)"])[:200]:
        services.echo(f"  {clean(line, 200)}")
    for url, allowed in results:
        services.echo(f"{'Allowed' if allowed else 'DISALLOWED'}: {url}")
    services.echo("Before adding it, also read the site's terms. If they ban automated access, leave it out.")
    return 0


def send_test(services: Services, args) -> int:
    text = ("This is a test from the Career Site Alarm. If you can read it in your inbox, and it "
            "arrived unread, delivery works.\n\nNothing was read from any employer's site.\n")
    try:
        send(services, "Site alarm: test notice", text)
    except MailError as exc:
        services.echo(f"The test notice was NOT delivered: {exc}")
        return 1
    services.echo("The mailbox accepted the test notice.")
    return 0


# --- the command line -------------------------------------------------------

def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="alarm.cmd", description="Career Site Alarm")
    commands = top.add_subparsers(dest="command", required=True)
    one = commands.add_parser("run", help="do one check")
    one.add_argument("--dry", action="store_true", help="read and print; send nothing, save only "
                     "refusals and robots.txt copies")
    one.add_argument("--lists-only", action="store_true", help="with --dry: open no job pages, count them")
    one.add_argument("--show-all", action="store_true", help="with --dry: show the roles of employers "
                     "marked private too")
    one.add_argument("--config", type=Path, help="with --dry: use this config file")
    one.add_argument("--scheduled", action="store_true", help="used by the scheduled task")
    one.set_defaults(action=run)
    commands.add_parser("status", help="recent checks, problems, stopped employers").set_defaults(action=status)
    two = commands.add_parser("clear", help="restart a stopped employer")
    two.add_argument("employer")
    two.set_defaults(action=clear)
    three = commands.add_parser("add-check", help="show an employer's robots.txt before adding it")
    three.add_argument("employer")
    three.add_argument("address", nargs="?")
    three.set_defaults(action=add_check)
    commands.add_parser("send-test", help="put one test notice in the inbox").set_defaults(action=send_test)
    return top


def main(argv=None, services: Services | None = None) -> int:
    top = parser()
    args = top.parse_args(argv)
    if args.command == "run":
        if not args.dry and (args.lists_only or args.show_all or args.config):
            top.error("--lists-only, --show-all, and --config need --dry")
        if args.dry and args.scheduled:
            top.error("--dry and --scheduled don't go together")
    if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    services = services or real_services(Paths())
    if args.command == "run" and args.config:
        services = replace(services, paths=replace(services.paths, config=args.config))
    if args.command == "status":
        return args.action(services, args)
    lock = InstanceLock(services.paths)
    if not lock.acquire():
        services.echo("Another copy of the alarm is running. Try again in a few minutes.")
        return 0 if getattr(args, "scheduled", False) else 3
    try:
        return args.action(services, args)
    finally:
        lock.release()


if __name__ == "__main__":
    sys.exit(main())
