"""The fetcher: robots.txt, pace, refusals, and addresses."""

import gzip
import unittest

from sitealarm.config import Employer, NeverContact
from sitealarm.fetch import (BadAddress, Disallowed, Fetcher, HostSkipped, Refused, Response,
                             Unreachable, looks_like_bot_check)

from . import samples as s
from .fakes import Clock, RobotsStore, Web

URL = "https://jobs.example/sitemap.xml"
EMPLOYER = Employer("Example", "radancy", URL)


class FetcherCase(unittest.TestCase):
    def setUp(self):
        self.clock = Clock(2026, 12, 28, 8, 45)
        self.web = Web(self.clock, {URL: s.sitemap()})
        self.store = RobotsStore()
        self.fetcher = self.new_check()

    def new_check(self, **kwargs):
        return Fetcher(self.store, get=self.web.get, now=self.clock.now,
                       monotonic=self.clock.monotonic, sleep=self.clock.sleep, **kwargs)


class Refusals(FetcherCase):
    def test_403_429_and_captcha_with_a_200(self):
        for answer in (403, 429, s.CAPTCHA_PAGE, Response(503, {}, s.CAPTCHA_PAGE),
                       202,                                  # a firewall's silent challenge
                       Response(200, {"x-amzn-waf-action": "challenge"}, b"<html></html>")):
            with self.subTest(str(answer)[:40]):
                self.setUp()
                self.web.pages[URL] = answer
                with self.assertRaises(Refused):
                    self.fetcher.fetch(EMPLOYER, URL)
                self.assertEqual(self.web.urls.count(URL), 1)       # never retried

    def test_refused_robots_txt(self):
        self.web.pages["https://jobs.example/robots.txt"] = 403
        with self.assertRaises(Refused):
            self.fetcher.fetch(EMPLOYER, URL)
        self.assertNotIn(URL, self.web.urls)

    def test_others_on_the_host_are_skipped_for_this_check_only(self):
        other = Employer("Other", "radancy", "https://jobs.example/other.xml")
        self.web.pages.update({URL: 429, other.url: s.sitemap()})
        with self.assertRaises(Refused):
            self.fetcher.fetch(EMPLOYER, URL)
        with self.assertRaises(HostSkipped):
            self.fetcher.fetch(other, other.url)
        self.assertNotIn(other.url, self.web.urls)
        self.assertEqual(self.new_check().fetch(other, other.url), s.sitemap())

    def test_server_error_and_timeout_are_not_refusals(self):
        for answer in (500, 503, "timeout"):
            self.web.pages[URL] = answer
            with self.assertRaises(Unreachable):
                self.fetcher.fetch(EMPLOYER, URL)


class BotChecks(unittest.TestCase):
    def test_recognized(self):
        for page in (s.CAPTCHA_PAGE,
                     b"<html><title>Access Denied</title><body>Reference #18</body></html>",
                     b"<html><body>Request unsuccessful. Incapsula incident ID: 12</body></html>",
                     b'<html><script src="https://ct.captcha-delivery.com/c.js"></script></html>',
                     b'{"url":"https://geo.captcha-delivery.com/captcha/"}',
                     b"<html><body><p>Are you a robot?</p></body></html>"):
            with self.subTest(page[:60]):
                self.assertTrue(looks_like_bot_check(page))

    def test_ordinary_pages_are_not_blocked(self):
        form = ('<script src="https://www.google.com/recaptcha/api.js"></script>'
                '<div class="g-recaptcha"></div>')
        long_text = b"<p>" + b"We build things with people who care. " * 80 + b"captcha</p>"
        for page in (s.posting_page(extra=form + "<p>" + "Duties and benefits. " * 40 + "</p>"),
                     s.jazzhr(("a1", "Lead", "Springfield, IL")), s.jazzhr(), s.phenom(), s.paylocity(),
                     s.sitemap("https://x.example/job/a/captcha-manager/1/2"),
                     b"# No automated access or captcha solving\nUser-agent: *\nDisallow: /x",
                     b"<html><body>" + long_text + b"</body></html>", s.greenhouse(), s.BROKEN_PAGE):
            with self.subTest(page[:60]):
                self.assertFalse(looks_like_bot_check(page))


class Robots(FetcherCase):
    ROBOTS = "https://jobs.example/robots.txt"

    def assert_blocked(self, text, url=URL, employer=EMPLOYER):
        self.web.pages[self.ROBOTS] = text
        with self.assertRaises(Disallowed):
            self.new_check().fetch(employer, url)
        self.assertNotIn(url, self.web.urls)
        self.store.saved.clear()

    def test_disallowed_paths_are_never_requested(self):
        self.assert_blocked(b"User-agent: *\nDisallow: /sitemap.xml")
        self.assert_blocked(b"User-agent: *\nDisallow: /*.xml$")
        self.assert_blocked(b"User-agent: career-site-alarm\nDisallow: /\n\nUser-agent: *\nAllow: /")
        self.assert_blocked(b"User-agent: *\nDisallow: /\n\nUser-agent: career-site-alarm\nAllow: /")

    def test_rules_for_other_agents_do_not_apply(self):
        self.web.pages[self.ROBOTS] = b"User-agent: SomeOtherBot\nDisallow: /\n\nUser-agent: *\nDisallow: /private"
        self.assertEqual(self.fetcher.fetch(EMPLOYER, URL), s.sitemap())

    def test_read_once_a_day_per_host(self):
        for _ in range(3):
            self.new_check().fetch(EMPLOYER, URL)
        self.assertEqual(self.web.urls.count(self.ROBOTS), 1)
        self.clock.set(2026, 12, 29, 8, 45)
        self.new_check().fetch(EMPLOYER, URL)
        self.assertEqual(self.web.urls.count(self.ROBOTS), 2)

    def test_robots_is_read_first(self):
        self.fetcher.fetch(EMPLOYER, URL)
        self.assertEqual(self.web.urls, [self.ROBOTS, URL])

    def test_unreadable_robots_means_no_list_request(self):
        for answer in (500, "timeout"):
            self.web.pages[self.ROBOTS] = answer
            with self.assertRaises(Unreachable):
                self.new_check().fetch(EMPLOYER, URL)
        self.assertNotIn(URL, self.web.urls)

    def test_401_blocks_everyone_but_ashby(self):
        self.web.pages[self.ROBOTS] = 401
        with self.assertRaises(Disallowed):
            self.fetcher.fetch(EMPLOYER, URL)
        ashby = Employer("Big Kite", "ashby", "https://api.ashbyhq.com/posting-api/job-board/bigkite-example")
        self.web.pages.update({"https://api.ashbyhq.com/robots.txt": 401, ashby.url: s.ashby()})
        self.assertEqual(self.fetcher.fetch(ashby, ashby.url), s.ashby())

    def test_ashby_rules_are_followed_if_they_appear(self):
        ashby = Employer("Big Kite", "ashby", "https://api.ashbyhq.com/posting-api/job-board/bigkite-example")
        self.web.pages["https://api.ashbyhq.com/robots.txt"] = b"User-agent: *\nDisallow: /posting-api"
        with self.assertRaises(Disallowed):
            self.fetcher.fetch(ashby, ashby.url)

    def test_paths_that_are_never_read(self):
        for reader, path in (("radancy", "/search-jobs/results"), ("radancy", "/en/search-jobs"),
                             ("successfactors", "/services/rss"), ("career_pages", "/jobs/search?query=garden")):
            with self.subTest(path), self.assertRaises(Disallowed):
                self.fetcher.fetch(Employer("Example", reader, URL), "https://jobs.example" + path)
        self.assertEqual(self.web.urls, [])


class Spacing(FetcherCase):
    def gaps(self):
        times = [t for t, _ in self.web.log]
        return [b - a for a, b in zip(times, times[1:])]

    def test_five_seconds_per_host(self):
        self.fetcher.fetch(EMPLOYER, URL)
        self.fetcher.fetch(EMPLOYER, URL)
        self.assertTrue(all(gap >= 5 for gap in self.gaps()), self.gaps())

    def test_never_under_five_even_if_an_employer_says_so(self):
        hasty = Employer("Hasty", "workday", URL, gap_seconds=1)
        self.fetcher.fetch(hasty, URL)
        self.fetcher.fetch(hasty, URL)
        self.assertGreaterEqual(min(self.gaps()), 5)

    def test_a_longer_crawl_delay_is_honored(self):
        self.web.pages["https://jobs.example/robots.txt"] = b"User-agent: *\nCrawl-delay: 12\n"
        self.fetcher.fetch(EMPLOYER, URL)
        self.fetcher.fetch(EMPLOYER, URL)
        self.assertGreaterEqual(min(self.gaps()), 12)

    def test_an_employer_can_have_a_longer_gap(self):
        slow = Employer("Slow", "workday", URL, gap_seconds=60)
        self.fetcher.fetch(slow, URL)
        self.fetcher.fetch(slow, URL)
        self.assertGreaterEqual(min(self.gaps()), 60)

    def test_an_impossible_crawl_delay_is_reported(self):
        self.web.pages["https://jobs.example/robots.txt"] = b"User-agent: *\nCrawl-delay: 86400\n"
        with self.assertRaises(BadAddress):
            self.fetcher.fetch(EMPLOYER, URL)


class Addresses(FetcherCase):
    def test_only_the_employers_own_hosts(self):
        for url in ("http://jobs.example/a", "https://other.example/a", "https://jobs.example:8443/a",
                    "https://user@jobs.example/a", "file:///c:/x", "https://jobs.example.evil.example/", ""):
            with self.subTest(url), self.assertRaises(BadAddress):
                self.fetcher.fetch(EMPLOYER, url)
        self.assertEqual(self.web.urls, [])

    def test_never_contact_is_checked_at_request_time_too(self):
        board = Employer("X", "workday", "https://www.linkedin.com/a")
        with self.assertRaisesRegex(BadAddress, "never-contact"):
            self.fetcher.fetch(board, board.url)
        with self.assertRaisesRegex(BadAddress, "never-contact"):
            self.new_check(never=NeverContact(names=("Example",))).fetch(EMPLOYER, URL)
        with self.assertRaisesRegex(BadAddress, "never-contact"):
            self.new_check(never=NeverContact(addresses=("jobs.example",))).fetch(EMPLOYER, URL)
        self.assertEqual(self.web.urls, [])

    def test_redirects(self):
        self.web.pages[URL] = Response(301, {"location": "/new.xml"})
        self.web.pages["https://jobs.example/new.xml"] = s.sitemap()
        self.assertEqual(self.fetcher.fetch(EMPLOYER, URL), s.sitemap())
        self.web.pages[URL] = Response(302, {"location": "https://elsewhere.example/new.xml"})
        with self.assertRaisesRegex(BadAddress, "another host"):
            self.fetcher.fetch(EMPLOYER, URL)
        self.web.pages[URL] = Response(302, {"location": URL})
        with self.assertRaisesRegex(BadAddress, "redirecting"):
            self.fetcher.fetch(EMPLOYER, URL)

    def test_missing_page(self):
        self.web.pages[URL] = 404
        with self.assertRaisesRegex(BadAddress, "404"):
            self.fetcher.fetch(EMPLOYER, URL)

    def test_compressed_reply(self):
        self.web.pages[URL] = Response(200, {"content-encoding": "gzip"}, gzip.compress(s.sitemap()))
        self.assertEqual(self.fetcher.fetch(EMPLOYER, URL), s.sitemap())


if __name__ == "__main__":
    unittest.main()
