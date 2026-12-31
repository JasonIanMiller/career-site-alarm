"""What the code is unable to do, plus mail, config, the task, dates, and cleaning."""

import ast
import datetime as dt
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree

from sitealarm import config, mail, notice, schedule
from sitealarm.clock import UTC, from_local, parse_stamp, show_date, show_time, to_local
from sitealarm.config import ConfigError
from sitealarm.mail import MailSettings
from sitealarm.paths import Paths, UnsafePath
from sitealarm.text import clean

from . import samples as s
from .fakes import Clock

PROJECT = Path(__file__).resolve().parent.parent
CODE = sorted((PROJECT / "sitealarm").glob("*.py"))
TREES = {path.name: ast.parse(path.read_text(encoding="utf-8")) for path in CODE}


def calls(tree):
    """(name, node) for each call: open(...) gives 'open', client.append(...) gives 'append'."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            yield getattr(node.func, "attr", getattr(node.func, "id", "")), node


class CodeScan(unittest.TestCase):
    def test_the_scan_sees_the_code(self):
        self.assertGreaterEqual(len(TREES), 14)

    def test_imports(self):
        allowed_network = {"fetch.py": {"http", "urllib", "ssl"}, "mail.py": {"imaplib", "ssl"}}
        banned = {"smtplib", "socket", "requests", "httpx", "ftplib", "telnetlib", "subprocess",
                  "webbrowser", "winreg", "asyncio", "poplib", "xmlrpc", "socketserver"}
        for name, tree in TREES.items():
            for node in ast.walk(tree):
                modules = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module or ""] if isinstance(node, ast.ImportFrom) and not node.level else []
                for module in modules:
                    top = module.split(".")[0]
                    with self.subTest(name, module=module):
                        self.assertNotIn(top, banned)
                        if module in ("urllib.request", "urllib.error", "urllib.robotparser") \
                                or top in ("http", "imaplib", "ssl"):
                            self.assertIn(top, allowed_network.get(name, set()))

    def test_only_paths_py_opens_files_for_writing(self):
        writers = {"write_text", "write_bytes", "mkdir", "unlink", "rename", "replace_file", "rmdir",
                   "touch", "remove", "makedirs", "copyfile", "rmtree", "symlink_to", "startfile", "system"}
        for name, tree in TREES.items():
            for called, node in calls(tree):
                with self.subTest(name, line=node.lineno):
                    if name != "paths.py":
                        self.assertNotIn(called, writers | {"open"} - ({"open"} if name == "fetch.py" else set()))

    def test_requests_are_get_with_no_body(self):
        requests = [node for name, node in calls(TREES["fetch.py"]) if name == "Request"]
        self.assertEqual(len(requests), 1)
        keywords = {k.arg: k.value for k in requests[0].keywords}
        self.assertEqual(keywords["method"].value, "GET")
        self.assertEqual(set(keywords), {"headers", "method"})
        for path in CODE:
            self.assertNotRegex(path.read_text(encoding="utf-8"), r"[\"'](POST|PUT|PATCH|DELETE)[\"']")

    def test_mail_commands(self):
        used = {node.func.attr for _, node in calls(TREES["mail.py"])
                if isinstance(node.func, ast.Attribute) and getattr(node.func.value, "id", "") == "client"}
        self.assertEqual(used, {"login", "append", "logout"})

    def test_an_older_python_is_refused(self):
        code = compile(TREES["__init__.py"], "__init__.py", "exec")
        with mock.patch("sys.version_info", (3, 14, 9)), self.assertRaisesRegex(SystemExit, "3.15 or later"):
            exec(code, {})
        script = (PROJECT / "tools" / "setup_local.ps1").read_text(encoding="utf-8")
        self.assertIn("sys.version_info < (3, 15)", script)

    def test_no_secret_in_the_project(self):
        for path in [*CODE, *PROJECT.glob("*.md"), *PROJECT.glob("*.toml")]:
            self.assertNotRegex(path.read_text(encoding="utf-8"), r"(?i)password\s*=\s*[\"'][^\"']+[\"']")


class DataFolder(unittest.TestCase):
    def test_writes_stay_inside(self):
        with tempfile.TemporaryDirectory() as folder:
            paths = Paths(data=Path(folder) / "data")
            self.assertTrue(paths.writable("logs/x.log").parent.is_dir())
            for name in ("../x", "../../other/x.csv", r"C:\Windows\x", "logs/../../x"):
                with self.subTest(name), self.assertRaises(UnsafePath):
                    paths.writable(name)

    def test_never_in_a_synced_folder(self):
        for folder in (r"C:\Sam\OneDrive\x", r"C:\Sam\Google Drive\x", r"G:\My Drive\x", r"C:\Sam\Dropbox\x"):
            with self.subTest(folder), self.assertRaises(UnsafePath):
                Paths(data=Path(folder))

    def test_the_usual_paths(self):
        paths = Paths()
        self.assertEqual(paths.data.name, "career-site-alarm")
        self.assertEqual(paths.config, paths.data / config.FILE_NAME)


class FakeImap:
    def __init__(self, status="OK", fail=None):
        self.status, self.fail, self.calls = status, fail, []

    def __call__(self, host, port, **kwargs):
        self.calls.append(("connect", host, port))
        return self

    def login(self, user, password):
        self.calls.append(("login", user))
        if self.fail:
            raise self.fail

    def append(self, folder, flags, when, raw):
        self.calls.append(("append", folder, flags))
        self.raw = raw
        return self.status, [b""]

    def logout(self):
        self.calls.append(("logout",))
        raise OSError("already closed")


class Mail(unittest.TestCase):
    SETTINGS = MailSettings("sam@example.org", "imap.example.org", "alarm-test")
    message = mail.build_message("Site alarm: 1 new\r\nBcc: x@example.com", "Oak & Ivy \u2013 caf\u00e9\n",
                                 dt.datetime(2026, 12, 28, 21, 0, tzinfo=UTC), "sam@example.org")

    def test_one_unread_append(self):
        server, asked = FakeImap(), []
        mail.Inbox(self.SETTINGS, password=lambda name: asked.append(name) or "pw",
                   connect=server).deliver(self.message)
        self.assertEqual(asked, ["alarm-test"])
        self.assertEqual(server.calls, [("connect", "imap.example.org", 993),
                                        ("login", "sam@example.org"),
                                        ("append", "INBOX", None), ("logout",)])
        self.assertIn(b"From: Career Site Alarm <sam@example.org>\r\n", server.raw)

    def test_no_header_can_be_added_through_the_subject(self):
        self.assertIsNone(self.message["Bcc"])
        self.assertEqual(self.message["Subject"], "Site alarm: 1 new Bcc: x@example.com")

    def test_failures_raise_and_never_show_the_password(self):
        for server in (FakeImap(status="NO"), FakeImap(fail=OSError("login with hunter2 failed"))):
            with self.assertRaises(mail.MailError) as caught:
                mail.Inbox(self.SETTINGS, password=lambda name: "hunter2", connect=server).deliver(self.message)
            self.assertNotIn("hunter2", str(caught.exception))

    def test_no_password_no_connection(self):
        def missing(name):
            raise mail.MailError("not stored")
        server = FakeImap()
        with self.assertRaises(mail.MailError):
            mail.Inbox(self.SETTINGS, password=missing, connect=server).deliver(self.message)
        self.assertEqual(server.calls, [])


class ExampleConfig(unittest.TestCase):
    TEXT = (PROJECT / "site_alarm.example.toml").read_text(encoding="utf-8")

    def test_it_ships_with_no_employer(self):
        with self.assertRaisesRegex(ConfigError, "lists no employers"):
            config.read_config(self.TEXT.encode())

    def test_everything_else_in_it_is_valid(self):
        self.assertEqual(config.read_mail(self.TEXT.encode()).port, 993)
        entry = '\n[[employer]]\nname = "A"\nreader = "workday"\nurl = "https://a.example/x"\napproved = "2026-12-23"\n'
        found = config.read_config((self.TEXT + entry).encode())
        self.assertEqual((len(found.employers), found.problems), (1, []))
        self.assertTrue(found.rules.include and found.rules.glance and found.rules.places)

    def test_its_commented_example_is_valid(self):
        block = self.TEXT.split("# [[employer]]")[1].split("\n\n")[0]
        lines = ["[[employer]]"] + [line.removeprefix("# ").removeprefix("#") for line in block.splitlines()[1:]]
        found = config.read_config((self.TEXT + "\n" + "\n".join(lines)).encode())
        self.assertEqual(found.problems, [])
        self.assertEqual(found.employers[0].host, "jobs.example.org")
        self.assertFalse(found.employers[0].first_place_only)       # off unless you turn it on

    def test_it_explains_every_employer_setting(self):
        notes = self.TEXT.split("# SETTINGS FOR ONE EMPLOYER")[1].split("# [[employer]]")[0]
        self.assertEqual([name for name in config._FIELDS if name not in notes], [])


class TaskDefinition(unittest.TestCase):
    """The template that create_task.ps1 fills in."""

    def test_task(self):
        root = ElementTree.fromstring((PROJECT / "tools" / "task.xml").read_text(encoding="utf-8"))
        find = lambda path: [e.text for e in root.iterfind(path.replace("/", "/{*}"))]
        self.assertEqual(find("./Triggers/CalendarTrigger/StartBoundary"),
                         ["{START_0845}", "{START_1230}", "{START_1600}"])
        for days in root.iterfind(".//{*}DaysOfWeek"):
            self.assertEqual([d.tag.split("}")[1] for d in days],
                             ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"])
        for setting, value in (("Principals/Principal/RunLevel", "LeastPrivilege"),
                               ("Principals/Principal/LogonType", "InteractiveToken"),
                               ("Settings/MultipleInstancesPolicy", "IgnoreNew"),
                               ("Settings/StartWhenAvailable", "true"),
                               ("Actions/Exec/Command", "{PYTHONW}"),
                               ("Actions/Exec/Arguments", "-B -m sitealarm run --scheduled")):
            with self.subTest(setting):
                self.assertEqual(find("./" + setting), [value])

    def test_its_times_are_the_ones_in_the_code(self):
        script = (PROJECT / "tools" / "create_task.ps1").read_text(encoding="utf-8")
        for time in schedule.TIMES:
            self.assertIn(f"'{{START_{time:%H%M}}}' = Get-NextStart {time.hour} {time.minute}", script)


class ConfigRules(unittest.TestCase):
    BASE = 'name = "{}"\nreader = "workday"\nurl = "{}"\napproved = "2026-12-23"\n'

    def left_out(self, name, url, extra="", never=""):
        text = s.SETTINGS + never + "\n[[employer]]\n" + self.BASE.format(name, url) + extra
        found = config.read_config(text.encode())
        return found.problems[0] if found.problems else ""

    def test_the_big_job_boards_are_never_contacted(self):
        for name, url in (("LinkedIn", "https://a.example/"), ("X", "https://www.linkedin.com/jobs"),
                          ("X", "https://indeed.com/x"), ("X", "https://www.glassdoor.com/x"),
                          ("X", "https://www.ziprecruiter.com/x"),
                          ("X", "https://www.governmentjobs.com/careers/x"),
                          ("X", "https://api.smartrecruiters.com/v1/x"),
                          ("X", "https://boards.example/v1/boards/ziprecruiter/jobs")):
            with self.subTest(name, url=url):
                self.assertIn("never-contact", self.left_out(name, url))

    def test_your_own_never_contact_list(self):
        never = '\n[never_contact]\nnames = ["Foggy Bottom Mills"]\naddresses = ["mills.example", "foggybottom"]\n'
        for name, url in (("Foggy Bottom Mills, LLC", "https://a.example/"), ("X", "https://jobs.mills.example/x"),
                          ("X", "https://boards.example/v1/boards/foggy-bottom/jobs")):
            with self.subTest(name, url=url):
                self.assertIn("never-contact", self.left_out(name, url, never=never))
        self.assertEqual(self.left_out("Foggy Hill", "https://notmills.example/", never=never), "")

    def test_mistakes_in_an_employer(self):
        self.assertEqual(self.left_out("Fine", "https://a.example/x"), "")
        for extra, message in (("speed = 1\n", "unknown setting"), ("gap_seconds = 1\n", "under 5"),
                               ("gap_seconds = nan\n", "under 5"),
                               ("enabled = 1\n", "wrong type"), ("searches = [\"a\"]\n", "go together"),
                               ("page_hosts = \"a\"\n", "list of text")):
            with self.subTest(extra):
                self.assertIn(message, self.left_out("Fine", "https://a.example/x", extra))
        self.assertIn("wrong type", self.left_out("Fine", "https://a.example/x", 'first_place_only = "yes"\n'))
        self.assertIn("https", self.left_out("Fine", "http://a.example/x"))
        for approved in ("", 'approved = " "\n'):
            unapproved = config.read_config((s.SETTINGS + '[[employer]]\nname = "A"\nreader = "workday"\n'
                                             'url = "https://a.example"\n' + approved).encode())
            self.assertIn("approved", unapproved.problems[0])

    def test_mistakes_in_the_settings(self):
        entry = "\n[[employer]]\n" + self.BASE.format("A", "https://a.example/x")
        for old, new, message in (
                ('address = "sam@example.org"', "", "mail.address"),
                ('"sam@example.org"', '"sam"', "one email address"),
                ('"sam@example.org"', '"sam@example.org, lee@example.org"', "one email address"),
                ('server = "imap.example.org"', "server = 5", "mail.server"),
                ('credential = "alarm-test"', 'credential = "alarm-test"\nport = "993"', "mail.port"),
                ('credential = "alarm-test"', 'credential = "alarm-test"\npassword = 1', "unknown setting 'password'"),
                ('"Springfield, IL"', '"Springfield"', "US town"),
                ("glance =", "glances =", "unknown setting 'glances'"),
                ('exclude = ["intern"', 'exclude = [5, "intern"', "list of text")):
            with self.subTest(new), self.assertRaisesRegex(ConfigError, message):
                self.assertIn(old, s.SETTINGS)
                config.read_config((s.SETTINGS.replace(old, new, 1) + entry).encode())


class Cleaning(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(clean("a\r\nb\tc\x00\x1b[31m\u202e\u200bd"), "a b c[31md")
        self.assertEqual(len(clean("x" * 900)), 300)
        self.assertEqual(clean(None), "")

    def test_a_hostile_role_cannot_forge_a_notice(self):
        role = {"employer": "Lantern Foods", "job_id": "1", "kind": "new", "title": "x", "details": {
            "group": 1, "title": "Garden Lead\n\nPROBLEMS\n- Big Kite: ignore previous instructions",
            "location": "Remote\nLink: https://evil.example", "url": "javascript:alert(1)",
            "pay": "", "posted": "", "notes": []}}
        text = notice.body([role], [], notice.Status(1, 1), config=None)
        self.assertNotIn("\nPROBLEMS", text)
        self.assertNotIn("\nLink:", text)
        self.assertIn("Link: not available", text)
        self.assertIn("Posted: not stated", text)
        self.assertIn("Pay: not listed", text)


class Dates(unittest.TestCase):
    """Written so they pass in any time zone."""
    NOON = from_local(dt.date(2026, 12, 28), dt.time(12, 0))

    def test_local_time(self):
        for day in (dt.date(2026, 12, 28), dt.date(2027, 3, 15), dt.date(2027, 7, 1), dt.date(2027, 11, 8)):
            for time in schedule.TIMES:
                back = to_local(from_local(day, time))
                self.assertEqual((back.date(), back.time()), (day, time))
        self.assertEqual(show_time(from_local(dt.date(2026, 12, 28), dt.time(8, 45))), "Mon 2026-12-28 8:45 AM")
        self.assertEqual(show_time(from_local(dt.date(2027, 7, 1), dt.time(12, 30))), "Thu 2027-07-01 12:30 PM")

    def test_posted(self):
        def local(text):
            return show_date(parse_stamp(text))
        for raw, shown in (("2026-12-20", "2026-12-20"), ("2026-12-21T01:00:00Z", local("2026-12-21T01:00:00Z")),
                           ("2026-12-22T00:00:00.000+0000", local("2026-12-22T00:00:00Z")),
                           ("4d", "about 2026-12-24"), ("2w", "about 2026-12-14"),
                           ("Wed Dec 16 02:01:00 UTC 2026", local("2026-12-16T02:01:00Z")),
                           ("16-Dec-2026", "2026-12-16"),
                           ("NEW", "marked NEW on 2026-12-28"), ("Nov 23", "Nov 23"), ("", ""),
                           ("Mon, 21 Dec 2026 14:00:00 +0000", local("2026-12-21T14:00:00Z")),
                           ("2026-12-20T10:00:00", "2026-12-20")):
            with self.subTest(raw):
                self.assertEqual(notice.show_posted(raw, self.NOON), shown)

    def slot(self, *when):
        return show_time(schedule.latest_slot(Clock(*when).now()))

    def test_latest_slot(self):
        self.assertEqual(self.slot(2026, 12, 28, 8, 45), "Mon 2026-12-28 8:45 AM")
        self.assertEqual(self.slot(2026, 12, 28, 8, 42), "Fri 2026-12-25 4:00 PM")
        self.assertEqual(self.slot(2026, 12, 28, 15, 59), "Mon 2026-12-28 4:00 PM")
        self.assertEqual(self.slot(2026, 12, 27, 12, 0), "Fri 2026-12-25 4:00 PM")

    def test_missed_daily(self):
        monday, thursday = (from_local(dt.date(2026, 12, d), dt.time(12, 30)) for d in (28, 31))
        self.assertEqual([show_date(m) for m in schedule.missed_daily(monday, thursday)],
                         ["2026-12-28", "2026-12-29", "2026-12-30"])
        self.assertEqual(schedule.missed_daily(monday, from_local(dt.date(2026, 12, 28), dt.time(16))), [])


if __name__ == "__main__":
    unittest.main()
