"""Whole checks against a pretend web and mailbox."""

import io
import json
import tempfile
import unittest
import unittest.mock
from contextlib import redirect_stdout
from pathlib import Path

from sitealarm.__main__ import main
from sitealarm.check import Services
from sitealarm.clock import parse_stamp, show_date
from sitealarm.paths import Paths
from sitealarm.store import Store

from . import samples as s
from .fakes import Clock, Mailbox, Web

BOARDS = "https://boards-api.example/v1/boards/{}/jobs"
LANTERN, WILLOW = BOARDS.format("lantern"), BOARDS.format("willow")      # two employers, one host
PARKS = "https://jobs.parks.example/sitemap.xml"
PINE = "https://pine.applytojob.example/apply"
POSTED = show_date(parse_stamp("2026-12-21T14:00:00Z"))                   # the samples' posting time, here

CONFIG = s.SETTINGS + f"""
[[employer]]
name = "Lantern Foods"
reader = "greenhouse"
url = "{LANTERN}"
approved = "2026-12-23"

[[employer]]
name = "Willow Works"
reader = "greenhouse"
url = "{WILLOW}"
approved = "2026-12-23"

[[employer]]
name = "Prairie Parks"
reader = "radancy"
url = "{PARKS}"
site = "https://jobs.parks.example/"
approved = "2026-12-23"

[[employer]]
name = "Pine Studio"
reader = "jazzhr"
url = "{PINE}"
approved = "2026-12-23"
"""

KITE = """
[[employer]]
name = "Big Kite"
reader = "phenom"
url = "https://careers.kite.example/search?keywords={words}"
searches = ["garden designer", "director"]
read_pages = false
approved = "2026-12-23"
"""
KITE_GARDEN = "https://careers.kite.example/search?keywords=garden%20designer"
KITE_DIRECTOR = "https://careers.kite.example/search?keywords=director"


def filler(first, count):
    """Greenhouse jobs that never pass."""
    return [(n, f"Nurse {n}", "Boston, MA") for n in range(first, first + count)]


def parks(*slugs):
    return s.sitemap(*(f"https://jobs.parks.example/job/{c}/{t}/42/{i}" for c, t, i in slugs),
                     *(f"https://jobs.parks.example/job/dallas/porter/42/{n}" for n in range(9000, 9012)))


class CheckCase(unittest.TestCase):
    config = CONFIG

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.paths = Paths(data=self.root / "data", config=self.root / "alarm.toml")
        self.paths.config.write_text(self.config, encoding="utf-8")
        self.clock = Clock(2026, 12, 28, 8, 45)          # a Monday
        self.mail = Mailbox()
        self.web = Web(self.clock, {
            LANTERN: s.greenhouse((1, "Greenhouse Lead", "Remote, USA"),
                                  (2, "Greenhouse Lead", "Remote, Canada"), *filler(100, 20)),
            LANTERN + "/1?pay_transparency=true":
                b'{"title": "x", "pay_input_ranges": [{"min_cents": 5200000, "max_cents": 6100000,'
                b' "currency_type": "USD"}]}',
            WILLOW: s.greenhouse((5, "Director, Orchards", "United States"), *filler(200, 20)),
            WILLOW + "/5?pay_transparency=true": b"{}",
            PARKS: parks(("springfield", "director-city-parks", 77),
                         ("springfield", "account-manager", 78)),
            "https://jobs.parks.example/job/springfield/director-city-parks/42/77":
                s.posting_page("Director, City Parks"),
            PINE: s.jazzhr(("b1", "Garden Planner (Remote)", "")),
            "https://pine.applytojob.example/apply/b1/Garden-Planner-(Remote)": s.BROKEN_PAGE})

    def command(self, *argv):
        self.out = []
        services = Services(paths=self.paths, get=self.web.get, deliver=self.mail.deliver,
                            now=self.clock.now, monotonic=self.clock.monotonic, sleep=self.clock.sleep,
                            echo=lambda line="": self.out.append(line))
        self.web.forget()
        return main(list(argv), services)

    def check(self, *when, expect=None):
        """A scheduled check at a local time. expect: how many notices it should send."""
        if when:
            self.clock.set(*when)
        before = len(self.mail.messages)
        code = self.command("run", "--scheduled")
        if expect is not None:
            self.assertEqual(len(self.mail.messages) - before, expect, self.mail.messages[before:])
        return code

    def store(self):
        store = Store(self.paths)
        self.addCleanup(store.close)
        return store

    def add_lantern(self, *jobs):
        self.web.pages[LANTERN] = s.greenhouse(
            (1, "Greenhouse Lead", "Remote, USA"),
            (2, "Greenhouse Lead", "Remote, Canada"), *filler(100, 20), *jobs)
        for job in jobs:
            self.web.pages.setdefault(f"{LANTERN}/{job[0]}?pay_transparency=true", b"{}")


class Rehearsal(CheckCase):
    def test_first_run_second_run_new_role_and_quiet_afternoon(self):
        # First run: one "Open now" notice with every role that passes.
        self.check(expect=1)
        subject, body = self.mail.last
        self.assertEqual(subject, "Site alarm: Open now, 4 roles (Lantern Foods, Willow Works, "
                                  "Prairie Parks, +1 more)")
        self.assertIn("OPEN NOW: TITLE MATCH", body)
        self.assertIn("OPEN NOW: WORTH A GLANCE", body)
        self.assertIn("Lantern Foods: Greenhouse Lead\n  Location: Remote, USA\n"
                      f"  Posted: {POSTED}\n  Pay: $52,000 - $61,000\n", body)
        self.assertIn("United States (remote not stated)", body)
        self.assertIn("Prairie Parks: Director, City Parks\n  Location: Springfield, IL", body)
        self.assertIn("4 of 4 checked.", body)
        self.assertNotIn("Canada", body)
        self.assertNotIn("Account", body)

        # A second check with nothing new sends nothing and opens no job page.
        self.check(2026, 12, 28, 12, 30, expect=0)
        self.assertEqual(len(self.web.urls), 4)
        self.assertFalse(any("robots" in u for u in self.web.urls))

        # The 4:00 PM notice goes out with nothing new.
        self.check(2026, 12, 28, 16, 0, expect=1)
        self.assertEqual(self.mail.last[0], "Site alarm: nothing new, 4 of 4 checked")

        # A new ID with a title seen before.
        self.add_lantern((3, "Greenhouse Lead", "Remote, USA"))
        self.check(2026, 12, 29, 8, 45, expect=1)
        subject, body = self.mail.last
        self.assertEqual(subject, "Site alarm: 1 new (Lantern Foods)")
        self.assertIn("WORTH A GLANCE", body)
        self.assertNotIn("OPEN NOW", body)
        self.assertIn("Same title seen on 2026-12-28.", body)
        self.assertIn("Pay: not listed", body)
        self.check(2026, 12, 29, 12, 30, expect=0)

    def test_an_employer_added_later_gets_its_own_open_now(self):
        self.check()
        self.paths.config.write_text(CONFIG + KITE, encoding="utf-8")
        self.web.pages[KITE_GARDEN] = s.phenom(s.phenom_job("c1", "Garden Designer", remote="Remote"))
        self.web.pages[KITE_DIRECTOR] = s.phenom(s.phenom_job("c2", "Director", ("Paris, France",), country="France"))
        self.check(2026, 12, 28, 12, 30, expect=1)
        self.assertEqual(self.mail.last[0], "Site alarm: Open now, 1 role (Big Kite)")

    def test_requests_are_spaced(self):
        self.check()
        last = {}
        for at, url in self.web.log:
            host = url.split("/")[2]
            self.assertGreaterEqual(at - last.get(host, -99), 5, url)
            last[host] = at


class Delivery(CheckCase):
    def test_a_failed_delivery_loses_nothing(self):
        self.mail.broken = True
        self.assertEqual(self.check(expect=0), 1)
        self.assertEqual(len(self.store().pending()), 4)
        self.mail.broken = False
        self.check(2026, 12, 28, 12, 30, expect=1)
        subject, body = self.mail.last
        self.assertIn("Open now, 4 roles", subject)
        self.assertIn("couldn't be delivered", body)
        self.check(2026, 12, 29, 8, 45, expect=0)

    def test_a_problem_in_a_failed_notice_is_still_reported(self):
        self.check()
        self.web.pages[PARKS] = s.BROKEN_PAGE
        self.mail.broken = True
        self.check(2026, 12, 28, 12, 30)
        self.mail.broken = False
        self.web.pages[PARKS] = parks()
        self.check(2026, 12, 29, 8, 45, expect=1)
        self.assertIn("PROBLEM, Prairie Parks can't be read", self.mail.last[0])
        self.assertIn("It has worked since.", self.mail.last[1])

    def test_a_crash_after_saving_loses_nothing(self):
        real = self.mail.deliver
        self.mail.deliver = lambda message, settings: 1 / 0
        self.assertEqual(self.check(), 1)                     # the crash notice fails the same way
        self.mail.deliver = real
        self.check(2026, 12, 28, 12, 30, expect=1)
        self.assertIn("Open now, 4 roles", self.mail.last[0])


class Refusals(CheckCase):
    def refuse(self, answer):
        self.check()
        self.web.pages[PARKS] = answer
        self.check(2026, 12, 28, 12, 30, expect=1)
        self.assertEqual(self.mail.last[0], "Site alarm: PROBLEM, Prairie Parks stopped")
        self.assertIn('clear "Prairie Parks"', self.mail.last[1])
        self.assertIn("3 of 4 checked.", self.mail.last[1])
        self.web.pages[PARKS] = parks()
        self.check(2026, 12, 28, 16, 0, expect=1)            # listed at 4:00 PM until cleared
        self.assertFalse(any("parks" in u for u in self.web.urls))
        self.assertEqual(self.mail.last[0], "Site alarm: PROBLEM, Prairie Parks stopped")
        self.check(2026, 12, 29, 8, 45, expect=0)            # but not at the other checks
        self.assertFalse(any("parks" in u for u in self.web.urls))
        self.assertEqual(self.command("clear", "prairie parks"), 0)
        self.check(2026, 12, 29, 12, 30, expect=0)
        self.assertIn(PARKS, self.web.urls)
        self.check(2026, 12, 29, 16, 0, expect=1)
        self.assertEqual(self.mail.last[0], "Site alarm: nothing new, 4 of 4 checked")

    def test_403(self):
        self.refuse(403)

    def test_429(self):
        self.refuse(429)

    def test_captcha_served_with_a_200(self):
        self.refuse(s.CAPTCHA_PAGE)

    def test_a_long_page_asking_for_a_human_check(self):
        self.refuse(b"<html><body><p>Verify you are human.</p>" + b"<p>Our privacy policy.</p>" * 200 + b"</body></html>")

    def test_robots_now_disallows_the_list(self):
        self.check()
        self.web.pages["https://jobs.parks.example/robots.txt"] = b"User-agent: *\nDisallow: /sitemap.xml"
        self.check(2026, 12, 29, 8, 45, expect=1)
        self.assertEqual(self.mail.last[0], "Site alarm: PROBLEM, Prairie Parks stopped")
        self.assertNotIn(PARKS, self.web.urls)

    def test_shared_address_skips_the_others_for_one_check(self):
        self.check()
        self.web.pages[LANTERN] = 429
        self.check(2026, 12, 28, 12, 30, expect=1)
        self.assertNotIn(WILLOW, self.web.urls)
        body = self.mail.last[1]
        self.assertIn("2 of 4 checked.", body)
        self.assertIn("Not checked: Willow Works (skipped this check: boards-api.example "
                      "refused Lantern Foods in this check)", body)
        self.check(2026, 12, 28, 16, 0)
        self.assertIn(WILLOW, self.web.urls)
        self.assertNotIn(LANTERN, self.web.urls)
        self.assertIn("3 of 4 checked.", self.mail.last[1])

    def test_a_refused_job_page_stops_the_employer_and_holds_the_role(self):
        page = "https://jobs.parks.example/job/springfield/director-city-parks/42/77"
        good, self.web.pages[page] = self.web.pages[page], 403
        self.check(expect=1)
        self.assertIn("PROBLEM, Prairie Parks stopped", self.mail.last[0])
        self.assertNotIn("City Parks", self.mail.last[1])
        self.assertIn("New roles left out of this notice: 1.", self.mail.last[1])
        self.web.pages[page] = good
        self.command("clear", "Prairie Parks")
        self.check(2026, 12, 28, 12, 30, expect=1)
        self.assertIn("City Parks", self.mail.last[1])

    def test_a_dry_run_refusal_sticks(self):
        self.web.pages[PARKS] = 403
        self.command("run", "--dry")
        self.assertEqual(self.mail.messages, [])
        store = self.store()
        self.assertEqual(list(store.stopped()), ["Prairie Parks"])
        self.assertEqual(store.known_ids("Lantern Foods"), set())
        self.check()
        self.assertFalse(any("parks" in u for u in self.web.urls))
        self.assertIn("PROBLEM, Prairie Parks stopped", self.mail.last[0])


class Trouble(CheckCase):
    def test_timeouts_are_reported_after_two_in_a_row(self):
        self.check()
        good = self.web.pages[PARKS]
        self.web.pages[PARKS] = "timeout"
        self.check(2026, 12, 28, 12, 30, expect=0)
        self.web.pages[PARKS] = 503
        self.check(2026, 12, 29, 8, 45, expect=1)
        self.assertEqual(self.mail.last[0], "Site alarm: PROBLEM, Prairie Parks not answering")
        self.check(2026, 12, 29, 12, 30, expect=0)           # same problem, no repeat
        self.web.pages[PARKS] = good
        self.check(2026, 12, 29, 16, 0, expect=1)
        self.assertEqual(self.mail.last[0], "Site alarm: nothing new, 4 of 4 checked")

    def test_one_failure_never_stops_the_others(self):
        for answer in (403, "timeout", s.BROKEN_PAGE, b"", 404, b"\xff" * 50):
            with self.subTest(str(answer)[:20]):
                self.setUp()
                self.web.pages[PARKS] = answer
                self.check(expect=1)
                self.assertIn("Open now, 3 roles", self.mail.last[0])
                self.assertIn(PINE, self.web.urls)

    def test_a_bug_in_one_reader_never_stops_the_others(self):
        from sitealarm.readers import READERS
        real = READERS["radancy"]
        READERS["radancy"] = lambda body, context: 1 / 0
        self.addCleanup(READERS.__setitem__, "radancy", real)
        self.check(expect=1)
        self.assertIn("PROBLEM, Prairie Parks failed; Open now, 3 roles", self.mail.last[0])

    def test_unreadable_list_is_reported_and_ids_are_kept(self):
        self.check()
        good, self.web.pages[PARKS] = self.web.pages[PARKS], s.BROKEN_PAGE
        self.check(2026, 12, 28, 12, 30, expect=1)
        self.assertEqual(self.mail.last[0], "Site alarm: PROBLEM, Prairie Parks can't be read")
        self.web.pages[PARKS] = good
        self.check(2026, 12, 29, 8, 45, expect=0)

    def test_moved_list_is_reported(self):
        from sitealarm.fetch import Response
        self.check()
        self.web.pages[PARKS] = Response(301, {"location": "https://other.example/sitemap.xml"})
        self.check(2026, 12, 28, 12, 30, expect=1)
        self.assertIn("leads to another host, other.example", self.mail.last[1])

    def test_a_list_that_drops_to_zero_and_comes_back(self):
        self.check()
        good, self.web.pages[PARKS] = self.web.pages[PARKS], s.sitemap()
        self.check(2026, 12, 28, 12, 30, expect=1)
        self.assertEqual(self.mail.last[0], "Site alarm: PROBLEM, Prairie Parks list looks broken")
        self.assertIn("dropped from 14 jobs to none", self.mail.last[1])
        self.web.pages[PARKS] = good
        self.check(2026, 12, 29, 8, 45, expect=0)

    def test_a_list_cut_in_half_is_not_used_until_the_next_read(self):
        self.check()
        few = [f"https://jobs.parks.example/job/dallas/porter/42/{n}" for n in range(9000, 9004)]
        new = "https://jobs.parks.example/job/remote/garden-director/42/500"
        self.web.pages[new] = s.posting_page("Garden Director", remote=True)
        self.web.pages[PARKS] = s.sitemap(new, *few)
        self.check(2026, 12, 28, 12, 30, expect=1)
        self.assertIn("dropped from 14 jobs to 5", self.mail.last[1])
        self.assertNotIn("Garden Director", self.mail.last[1])
        self.check(2026, 12, 29, 8, 45, expect=1)            # the same size again: real, and nothing lost
        self.assertEqual(self.mail.last[0], "Site alarm: 1 new (Prairie Parks)")
        self.assertIn("Garden Director", self.mail.last[1])

    def test_a_short_list_may_go_to_zero(self):
        self.check()
        self.web.pages[PINE] = s.jazzhr()
        self.check(2026, 12, 28, 12, 30, expect=0)
        self.check(2026, 12, 28, 16, 0, expect=1)
        self.assertEqual(self.mail.last[0], "Site alarm: nothing new, 4 of 4 checked")
        self.assertEqual(self.mail.last[1].count("went from 1 to no jobs"), 1)
        self.check(2026, 12, 29, 16, 0, expect=1)            # mentioned once
        self.assertNotIn("no jobs", self.mail.last[1])

    def test_more_than_20_new_roles_become_a_count(self):
        self.check()
        self.web.pages[PARKS] = parks(*(("springfield", f"garden-planner-{n}", n) for n in range(21)))
        self.check(2026, 12, 28, 12, 30, expect=1)
        subject, body = self.mail.last
        self.assertEqual(subject, "Site alarm: 21 new (Prairie Parks)")
        self.assertIn("Prairie Parks: 21 new roles pass or might pass.", body)
        self.assertIn("https://jobs.parks.example/", body)
        self.assertNotIn("Garden Planner 3", body)
        self.assertFalse(any("/job/" in u for u in self.web.urls))
        self.check(2026, 12, 29, 8, 45, expect=0)

    def test_job_page_missing_or_timing_out_still_alerts(self):
        page = "https://jobs.parks.example/job/springfield/director-city-parks/42/77"
        for answer in (404, "timeout"):
            with self.subTest(answer):
                self.setUp()
                self.web.pages[page] = answer
                self.check(expect=1)
                self.assertIn("Springfield (state not stated)", self.mail.last[1])
                self.assertIn("Its job page couldn't be read", self.mail.last[1])

    def test_three_failed_job_pages_in_a_row_end_the_requests(self):
        self.web.pages[PARKS] = parks(*(("springfield", f"director-{n}", n) for n in range(1, 7)))
        for n in range(1, 7):
            self.web.pages[f"https://jobs.parks.example/job/springfield/director-{n}/42/{n}"] = 404
        self.check(expect=1)
        self.assertEqual(sum("/director-" in url for url in self.web.urls), 3)
        self.assertIn("New roles left out of this notice: 4.", self.mail.last[1])


class ConfigFile(CheckCase):
    def test_a_config_that_breaks_later_is_still_reported_by_mail(self):
        for text in (None, "not = [toml", ""):
            with self.subTest(text):
                self.setUp()
                self.check()
                self.paths.config.unlink() if text is None else self.paths.config.write_text(text)
                self.check(2026, 12, 28, 12, 30, expect=1)
                self.assertEqual(self.web.urls, [])
                self.assertEqual(self.mail.last[0], "Site alarm: PROBLEM, config file can't be read")
                self.assertEqual(self.mail.settings[-1], self.mail.settings[0])
                self.check(2026, 12, 29, 8, 45, expect=0)            # said once, then at 4:00 PM
                self.paths.config.write_text(CONFIG)
                self.check(2026, 12, 29, 12, 30, expect=0)

    def test_a_mistake_outside_the_mail_table_is_reported_on_the_first_run(self):
        self.paths.config.write_text(CONFIG.replace('"Springfield, IL"', '"Springfield"'))
        self.check(expect=1)
        self.assertEqual(self.web.urls, [])
        self.assertIn("write a US town like", self.mail.last[1])

    def test_with_no_mailbox_settings_yet_the_notice_waits(self):
        self.paths.config.unlink()
        self.assertEqual(self.check(expect=0), 1)
        self.assertEqual(self.web.urls, [])
        self.assertIn("there are no mailbox settings", self.store().last_notice()["error"])
        self.paths.config.write_text(CONFIG)
        self.check(2026, 12, 28, 12, 30, expect=1)
        self.assertIn("couldn't be delivered", self.mail.last[1])

    def test_the_saved_mail_settings_hold_no_password(self):
        self.check()
        self.assertEqual(json.loads(self.paths.last_mail.read_text(encoding="utf-8")),
                         {"address": "sam@example.org", "server": "imap.example.org",
                          "credential": "alarm-test", "port": 993})

    def test_changed_mail_settings_are_used(self):
        self.check()
        self.paths.config.write_text(CONFIG.replace("sam@example.org", "lee@example.org"))
        self.check(2026, 12, 28, 16, 0, expect=1)
        self.assertEqual(self.mail.settings[-1].address, "lee@example.org")

    def test_a_bad_config_entry_is_left_out_and_reported(self):
        self.paths.config.write_text(
            CONFIG + '[[employer]]\nname = "Foggy Bottom Mills"\nreader = "workday"\n'
                     'url = "https://mills.example/x"\napproved = "x"\n'
                     '[never_contact]\nnames = ["Foggy Bottom"]\n')
        self.check(expect=1)
        self.assertIn("PROBLEM, config entry left out", self.mail.last[0])
        self.assertIn("Foggy Bottom is on the never-contact list", self.mail.last[1])
        self.assertFalse(any("mills" in u for u in self.web.urls))


    def test_the_fetcher_gets_your_never_contact_list(self):
        from sitealarm import check
        self.paths.config.write_text(CONFIG + '\n[never_contact]\nnames = ["Foggy Bottom"]\n')
        made = []

        class Watched(check.Fetcher):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                made.append(self)

        with unittest.mock.patch.object(check, "Fetcher", Watched):
            self.check()
        self.assertEqual([fetcher.never.names for fetcher in made], [("Foggy Bottom",)])


class Schedule(CheckCase):
    def test_a_missed_check_runs_once(self):
        self.check()
        self.check(2026, 12, 28, 15, 0, expect=0)            # catches up 12:30
        self.assertTrue(self.web.urls)
        self.check(2026, 12, 28, 15, 1, expect=0)            # a second start does nothing
        self.assertEqual(self.web.urls, [])

    def test_late_4pm_check_sends_its_notice(self):
        self.check()
        self.check(2026, 12, 29, 7, 30, expect=1)
        self.assertIn("nothing new, 4 of 4 checked", self.mail.last[0])
        self.assertIn("The check due Mon 2026-12-28 4:00 PM ran late", self.mail.last[1])
        self.check(2026, 12, 29, 8, 45, expect=0)

    def test_a_skipped_4pm_check_is_mentioned_in_the_next_notice(self):
        self.check(2026, 12, 31, 12, 30)                     # Thursday
        self.check(2027, 1, 4, 8, 45, expect=0)              # Monday: noted, no notice of its own
        self.check(2027, 1, 4, 16, 0, expect=1)
        self.assertIn("The 4:00 PM check on Thu 2026-12-31 never ran.", self.mail.last[1])
        self.assertIn("The 4:00 PM check on Fri 2027-01-01 never ran.", self.mail.last[1])

    def test_a_run_by_hand_does_not_replace_a_check(self):
        self.command("run")
        self.assertIn("Open now", self.mail.last[0])
        self.check(expect=0)
        self.assertTrue(self.web.urls)


class Searches(CheckCase):
    """An employer whose list is read by search words, first page only."""
    config = s.SETTINGS + KITE

    def setUp(self):
        super().setUp()
        self.web.pages[KITE_GARDEN] = self.page("p", 0)
        self.web.pages[KITE_DIRECTOR] = self.page("d", 0)

    @staticmethod
    def page(letter, first):
        return s.phenom(*(s.phenom_job(f"{letter}{n}", f"Nurse {n}") for n in range(first, first + 10)))

    def test_all_ten_new_is_mentioned_quietly(self):
        self.check(expect=0)
        self.web.pages[KITE_GARDEN] = self.page("p", 50)
        self.check(2026, 12, 28, 12, 30, expect=0)
        self.check(2026, 12, 28, 16, 0, expect=1)
        self.assertIn('All 10 jobs on the first page for "garden designer" are new', self.mail.last[1])
        self.assertNotIn('"director"', self.mail.last[1])

    def test_job_pages_are_never_opened(self):
        self.web.pages[KITE_GARDEN] = s.phenom(s.phenom_job("x", "Garden Designer (Remote)"))
        self.check(expect=1)
        self.assertEqual([u for u in self.web.urls if "robots" not in u], [KITE_GARDEN, KITE_DIRECTOR])

    def test_one_failed_search_does_not_waste_the_other(self):
        self.check()
        self.web.pages[KITE_GARDEN] = "timeout"
        self.web.pages[KITE_DIRECTOR] = s.phenom(s.phenom_job("new", "Director", remote="Remote"))
        self.check(2026, 12, 28, 12, 30, expect=1)
        self.assertEqual(self.mail.last[0], "Site alarm: 1 new (Big Kite)")
        self.assertIn("0 of 1 checked.", self.mail.last[1])

    def test_a_refused_search_ends_the_rest(self):
        self.web.pages[KITE_GARDEN] = 403
        self.check(expect=1)
        self.assertNotIn(KITE_DIRECTOR, self.web.urls)


class RunTogetherAddresses(CheckCase):
    """SuccessFactors addresses run the city and the title together, and some pages name no place."""
    BASE = "https://careers.clover.example/job/"
    config = s.SETTINGS + """
[[employer]]
name = "Clover Mills"
reader = "successfactors"
url = "https://careers.clover.example/sitemap.xml"
approved = "2026-12-23"
"""

    def notice_for(self, slug, page):
        address = f"{self.BASE}{slug}/1/"
        self.web.pages["https://careers.clover.example/sitemap.xml"] = s.sitemap(address)
        self.web.pages[address] = page
        self.check(2026, 12, 28, 16, 0, expect=1)
        return self.mail.last[1]

    def test_a_city_abroad_in_the_address_is_left_out(self):
        body = self.notice_for("Velkany-Garden-Planner-ParksPaths", s.placeless_page("Garden Planner - Parks/Paths"))
        self.assertNotIn("Garden Planner", body)

    def test_a_city_abroad_in_the_street_field_is_left_out(self):
        body = self.notice_for("Velkany-Garden-Planner-%28XYZ%29-999-01",
                               s.street_page("Garden Planner (XYZ)", "Velkany, SK, 999 01"))
        self.assertNotIn("Garden Planner", body)

    def test_no_city_in_the_address_is_kept(self):
        body = self.notice_for("Garden-Planner", s.placeless_page("Garden Planner"))
        self.assertIn("Clover Mills: Garden Planner\n  Location: Location not stated", body)

    def test_your_town_without_a_state_is_kept(self):
        body = self.notice_for("Springfield-Garden-Planner", s.placeless_page("Garden Planner"))
        self.assertIn("Clover Mills: Garden Planner\n  Location: Location not stated", body)

    def test_your_town_is_kept_even_if_the_title_was_shortened(self):
        body = self.notice_for("Springfield-Area-Garden-Planner", s.placeless_page("Garden Planner"))
        self.assertIn("Clover Mills: Garden Planner", body)

    def test_what_the_page_says_beats_the_address(self):
        body = self.notice_for("Velkany-Garden-Planner", s.labeled_page("Garden Planner", "Springfield, IL"))
        self.assertIn("Clover Mills: Garden Planner\n  Location: Springfield, IL", body)
        self.setUp()
        body = self.notice_for("Velkany-Garden-Planner", s.labeled_page("Garden Planner", "", "Remote"))
        self.assertIn("Clover Mills: Garden Planner\n  Location: Marked remote", body)

    def test_a_title_shortened_on_the_page_is_not_a_city(self):
        for start in ("Head", "Chief", "Interim", "Technical", "Digital", "Business", "Group", "Nationwide",
                      "Telework", "Work-From-Home"):
            with self.subTest(start):
                self.setUp()
                body = self.notice_for(f"{start}-Garden-Planner", s.placeless_page("Garden Planner"))
                self.assertIn("Clover Mills: Garden Planner\n  Location: Location not stated", body)

    def test_a_remote_role_is_kept(self):
        body = self.notice_for("Velkany-Garden-Planner-%28Remote-US%29", s.placeless_page("Garden Planner (Remote US)"))
        self.assertIn("Clover Mills: Garden Planner (Remote US)", body)


class YourTownInAList(CheckCase):
    """A role in your town whose list leaves out the state, or puts the country first."""

    def add(self, place, page=b"{}"):
        self.check()
        self.add_lantern((3, "Garden Planner", place))
        self.page = LANTERN + "/3?pay_transparency=true"
        self.web.pages[self.page] = page

    def test_no_state_opens_the_job_page(self):
        for page, expected in ((b'{"location": {"name": "Springfield, IL"}}', "Location: Springfield, IL\n"),
                               (b'{"location": {"name": "Springfield, US"}}', "Location: Springfield (state not stated)"),
                               (b"{}", "Location: Springfield, US (state not stated)"),
                               (404, "Location: Springfield, US (state not stated)"),
                               (b'{"location": {"name": "Springfield, MO"}}', "")):
            with self.subTest(page):
                self.setUp()
                self.add("Springfield, US", page)
                self.check(2026, 12, 28, 12, 30, expect=1 if expected else 0)
                self.assertIn(self.page, self.web.urls)
                self.assertIn(expected, self.mail.last[1])

    def test_no_state_and_no_job_pages_is_sent(self):
        self.paths.config.write_text(CONFIG.replace(f'url = "{LANTERN}"\n', f'url = "{LANTERN}"\nread_pages = false\n'),
                                     encoding="utf-8")
        self.add("Springfield, United States")
        self.check(2026, 12, 28, 12, 30, expect=1)
        self.assertNotIn(self.page, self.web.urls)
        self.assertIn("Location: Springfield, United States (state not stated)", self.mail.last[1])

    def test_country_first_is_sent(self):
        self.add("US-IL-Springfield")
        self.check(2026, 12, 28, 12, 30, expect=1)
        self.assertIn("Location: Springfield, IL\n", self.mail.last[1])

    def test_places_elsewhere_open_no_page(self):
        for place in ("US-MO-Springfield", "Springfield, MO, US", "Dallas, US"):
            with self.subTest(place):
                self.setUp()
                self.add(place)
                self.check(2026, 12, 28, 12, 30, expect=0)
                self.assertNotIn(self.page, self.web.urls)


class SeveralPlaces(CheckCase):
    """first_place_only: the list names only the first of a role's places."""
    US = "United States"
    SITE = 'site = "https://jobs.parks.example/"\n'
    config = CONFIG.replace(SITE, SITE + "first_place_only = true\n")

    def add(self, city, page, *, slug="garden-planner"):
        """One new job at the second check. Returns its page's address."""
        self.check()
        address = f"https://jobs.parks.example/job/{city}/{slug}/42/500"
        self.web.pages[PARKS] = parks((city, slug, 500))
        self.web.pages[address] = page
        return address

    def test_remote_in_a_later_place_is_sent(self):
        self.add("ohio", s.places_page("Garden Planner", ("", "Ohio", self.US), ("", "Illinois", self.US),
                                       ("", "", "Remote")))
        self.check(2026, 12, 28, 12, 30, expect=1)
        self.assertEqual(self.mail.last[0], "Site alarm: 1 new (Prairie Parks)")
        self.assertIn("Illinois, United States; Remote", self.mail.last[1])

    def test_your_town_in_a_later_place_is_sent(self):
        self.add("fresno", s.places_page("Garden Planner", ("Fresno", "California", self.US),
                                         ("Springfield", "Illinois", self.US)))
        self.check(2026, 12, 28, 12, 30, expect=1)
        self.assertIn("Location: Springfield, IL (one of several offices)", self.mail.last[1])

    def test_no_place_of_yours_is_left_out_and_read_once(self):
        for places in ([("Fresno", "California", self.US), ("Dallas", "Texas", self.US)],
                       [("Springfield", "Missouri", self.US)], [("Velkany", "", "Slovakia")]):
            with self.subTest(places):
                self.setUp()
                address = self.add("fresno", s.places_page("Garden Planner", *places))
                self.check(2026, 12, 28, 12, 30, expect=0)
                self.assertEqual(self.web.urls.count(address), 1)
                self.check(2026, 12, 29, 8, 45, expect=0)
                self.assertNotIn(address, self.web.urls)

    def test_an_unreadable_page_loses_nothing(self):
        for page in (404, "timeout", s.BROKEN_PAGE):
            with self.subTest(page):
                self.setUp()
                self.add("fresno", page)
                self.check(2026, 12, 28, 12, 30, expect=1)
                self.assertIn("Location: Fresno (other places not checked)", self.mail.last[1])

    def test_a_title_that_fails_opens_no_page(self):
        address = self.add("fresno", s.BROKEN_PAGE, slug="lift-operator")
        self.check(2026, 12, 28, 12, 30, expect=0)
        self.assertNotIn(address, self.web.urls)

    def test_without_job_pages_the_list_decides(self):
        self.paths.config.write_text(self.config.replace(self.SITE, self.SITE + "read_pages = false\n"),
                                     encoding="utf-8")
        address = self.add("fresno", s.BROKEN_PAGE)
        self.check(2026, 12, 28, 12, 30, expect=0)
        self.assertNotIn(address, self.web.urls)

    def test_off_unless_you_turn_it_on(self):
        self.paths.config.write_text(CONFIG, encoding="utf-8")
        address = self.add("fresno", s.places_page("Garden Planner", ("Springfield", "Illinois", self.US)))
        self.check(2026, 12, 28, 12, 30, expect=0)
        self.assertNotIn(address, self.web.urls)

    def test_a_page_the_alarm_may_not_open_sends_the_role(self):
        """As the example config warns: with no page to settle it, a role far away is sent."""
        address = self.add("fresno", s.places_page("Garden Planner", ("Fresno", "California", self.US)))
        self.web.pages["https://jobs.parks.example/robots.txt"] = b"User-agent: *\nDisallow: /job/"
        self.check(2026, 12, 29, 8, 45, expect=1)
        self.assertNotIn(address, self.web.urls)
        self.assertIn("Location: Fresno (other places not checked)", self.mail.last[1])


class DryRunAndCommands(CheckCase):
    config = CONFIG + """
[[employer]]
name = "Quiet Co"
reader = "jazzhr"
url = "https://careers.quiet.example/apply"
private = true
approved = "2026-12-23"
"""

    def setUp(self):
        super().setUp()
        self.web.pages["https://careers.quiet.example/apply"] = s.jazzhr(
            ("o1", "Director of Secret Things", "Springfield, IL"))
        self.web.pages["https://careers.quiet.example/apply/o1/Director-of-Secret-Things"] = b"<p>x</p>"

    def everything(self):
        return "\n".join(self.out) + (self.paths.data / "logs" / "alarm.log").read_text()

    def test_dry_run_prints_and_saves_nothing(self):
        self.assertEqual(self.command("run", "--dry"), 0)
        self.assertEqual(self.mail.messages, [])
        self.assertIn("Greenhouse Lead", "\n".join(self.out))
        store = self.store()
        self.assertEqual((store.known_ids("Lantern Foods"), store.checks(), store.problems()), (set(), [], []))

    def test_dry_run_hides_a_private_employer(self):
        self.command("run", "--dry")
        self.assertIn("Quiet Co: 1 jobs, 1 pass (roles hidden)", self.everything())
        self.assertNotIn("Secret", self.everything())
        self.command("run", "--dry", "--show-all")
        self.assertIn("Director of Secret Things", "\n".join(self.out))
        self.assertNotIn("Secret", (self.paths.data / "logs" / "alarm.log").read_text())

    def test_the_real_notice_includes_it(self):
        self.check(expect=1)
        self.assertIn("Quiet Co: Director of Secret Things", self.mail.last[1])

    def test_near_misses_are_shown(self):
        self.add_lantern((8, "Garden Lead", "Springfield, MO"))
        self.command("run", "--dry")
        self.assertIn("  near miss: Garden Lead | Springfield, MO", self.out)

    def test_lists_only_opens_no_job_page(self):
        self.command("run", "--dry", "--lists-only")
        lists = [u for u in self.web.urls if "robots" not in u]
        self.assertEqual(len(lists), 5)
        self.assertIn("Prairie Parks: 1", "\n".join(self.out))

    def test_dry_run_with_another_config(self):
        other = self.root / "draft.toml"
        self.paths.config.rename(other)
        self.assertEqual(self.command("run", "--dry", "--config", str(other)), 0)
        self.assertIn("5 of 5 checked", "\n".join(self.out))

    def test_live_runs_take_no_dry_options(self):
        with self.assertRaises(SystemExit), redirect_stdout(io.StringIO()), \
                unittest.mock.patch("sys.stderr", io.StringIO()):
            self.command("run", "--config", "x")

    def test_status(self):
        self.command("status")
        self.assertEqual(self.out, ["The alarm has never run."])
        self.web.pages[PARKS] = 429
        self.check()
        self.command("status")
        text = "\n".join(self.out)
        self.assertIn("4 of 5 checked", text)
        self.assertIn("Prairie Parks: jobs.parks.example answered 429", text)
        self.assertEqual(self.web.urls, [])

    def test_send_test(self):
        self.assertEqual(self.command("send-test"), 0)
        self.assertEqual(self.mail.last[0], "Site alarm: test notice")
        self.mail.broken = True
        self.assertEqual(self.command("send-test"), 1)
        self.assertEqual(self.web.urls, [])

    def test_clear_unknown(self):
        self.assertEqual(self.command("clear", "Nobody"), 1)

    def test_add_check(self):
        self.web.pages["https://new.example/robots.txt"] = b"User-agent: *\nDisallow: /jobs\n"
        self.assertEqual(self.command("add-check", "New Co", "https://new.example/jobs/list"), 0)
        self.assertEqual(self.web.urls, ["https://new.example/robots.txt"])
        self.assertIn("DISALLOWED: https://new.example/jobs/list", "\n".join(self.out))
        self.assertEqual(self.command("add-check", "Indeed", "https://jobs.example/x"), 1)
        self.assertEqual(self.command("add-check", "Prairie Parks"), 0)
        self.assertEqual(self.command("add-check", "Unknown"), 1)

    def test_add_check_obeys_your_never_contact_list(self):
        self.paths.config.write_text(self.config + '\n[never_contact]\nnames = ["New Co"]\naddresses = ["other.example"]\n')
        self.assertEqual(self.command("add-check", "New Co", "https://new.example/jobs/list"), 1)
        self.assertEqual(self.command("add-check", "Other", "https://jobs.other.example/list"), 1)
        self.paths.config.write_text("not = [toml")
        self.assertEqual(self.command("add-check", "Third", "https://third.example/list"), 1)
        self.assertEqual(self.web.urls, [])

    def test_add_check_before_there_is_a_config(self):
        self.paths.config.unlink()
        self.assertEqual(self.command("add-check", "New Co", "https://new.example/jobs"), 0)
        self.assertEqual(self.command("add-check", "New Co"), 1)

    def test_two_copies_never_run_together(self):
        from sitealarm.paths import InstanceLock
        lock = InstanceLock(self.paths)
        self.assertTrue(lock.acquire())
        try:
            self.check(expect=0)
            self.assertEqual(self.web.urls, [])
        finally:
            lock.release()

    def test_a_crash_is_logged_and_mailed(self):
        from sitealarm import check
        with unittest.mock.patch.object(check.Check, "_load", side_effect=RuntimeError("odd")):
            self.assertEqual(self.check(expect=1), 1)
        self.assertEqual(self.mail.last[0], "Site alarm: PROBLEM, the alarm crashed")
        self.assertIn("CRASHED: RuntimeError", self.everything())


if __name__ == "__main__":
    unittest.main()
