"""Title and location rules."""

import unittest

from sitealarm.config import read_config
from sitealarm.filters import (FAIL, GLANCE, PASS, TITLE_MATCH, UNKNOWN, locate, locate_after_page,
                               locate_job, title_group)
from sitealarm.jobpage import read_page
from sitealarm.places import read_place
from sitealarm.readers import READERS, ReadContext

from . import samples as s

EMPLOYER = '\n[[employer]]\nname = "A"\nreader = "workday"\nurl = "https://a.example/x"\napproved = "2026-12-23"\n'
RULES = read_config((s.SETTINGS + EMPLOYER).encode()).rules


def judge(reader, body, url="https://jobs.example/list"):
    """Run a one-job list through its real reader and both filters."""
    job, = READERS[reader](body, ReadContext(url, places=RULES.places))
    return job, title_group(job.title, RULES), locate_job(job, RULES)


class ReaderToVerdict(unittest.TestCase):
    """One made-up job per case, from its hiring system's format to the final answer."""

    def test_yello_one_office_of_many(self):
        offices = ", ".join(f"City{n}, NY" for n in range(22)) + ", Springfield, IL"
        _, group, where = judge("yello", s.yello(
            ("k1", "Senior Manager, Grounds &amp; Buildings", offices, "NEW")))
        self.assertEqual((group, where.status), (GLANCE, PASS))
        self.assertEqual(where.show, "Springfield, IL (one of several offices)")

    def test_yello_title_and_place_that_do_not_pass(self):
        _, group, _ = judge("yello", s.yello(("k2", "Junior Gardener", "Springfield, IL", "4d")))
        self.assertEqual(group, 0)
        _, group, where = judge("yello", s.yello(("k3", "Sr. Manager, Parks", "Miami, FL", "Nov 23")))
        self.assertEqual((group, where.status), (GLANCE, FAIL))

    def test_phenom_remote_in_title_beats_hybrid_field(self):
        _, group, where = judge("phenom", s.phenom(s.phenom_job(
            "c1", "Director, Plant Research (Remote)", remote="Hybrid")))
        self.assertEqual((group, where.status), (GLANCE, PASS))

    def test_phenom_other_country(self):
        _, group, where = judge("phenom", s.phenom(s.phenom_job(
            "c2", "Landscape Architect", ("Haifa, Israel",), country="Israel")))
        self.assertEqual((group, where.status), (TITLE_MATCH, FAIL))

    def test_greenhouse_remote(self):
        _, group, where = judge("greenhouse", s.greenhouse((1, "Greenhouse Lead", "Remote, USA")))
        self.assertEqual((group, where.status), (GLANCE, PASS))
        _, group, where = judge("greenhouse", s.greenhouse((2, "Greenhouse Lead", "Remote, Canada")))
        self.assertEqual((group, where.status, where.why), (GLANCE, FAIL, "another country"))

    def test_greenhouse_united_states_is_remote_not_stated(self):
        _, group, where = judge("greenhouse", s.greenhouse((3, "Director, Orchards", "United States")))
        self.assertEqual((group, where.status), (GLANCE, PASS))
        self.assertIn("remote not stated", where.show)

    def test_an_excluded_word_wins(self):
        _, group, _ = judge("greenhouse", s.greenhouse((4, "Director, Garden Sales", "Remote")))
        self.assertEqual(group, 0)

    def test_jazzhr_remote_in_the_title(self):
        _, group, where = judge("jazzhr", s.jazzhr(("b1", "Garden Planner (Remote)", "")))
        self.assertEqual((group, where.status), (TITLE_MATCH, PASS))
        _, group, where = judge("jazzhr", s.jazzhr(
            ("b2", "Crew Manager, Orchards - Harvest Lead (Remote - Mexico Only)", "")))
        self.assertEqual((group, where.status, where.why), (GLANCE, FAIL, "another country"))

    def test_radancy_waits_for_the_page_to_give_the_state(self):
        job, group, where = judge("radancy", s.sitemap(
            "https://x.example/job/springfield/director-city-parks/1/3"))
        self.assertEqual((group, where.status), (GLANCE, UNKNOWN))
        settled = locate_after_page(job, where, read_page(s.posting_page()), RULES)
        self.assertEqual((settled.status, settled.show), (PASS, "Springfield, IL"))

    def test_workday(self):
        _, group, where = judge("workday", s.sitemap(
            "https://x.example/careers/job/Springfield-IL/Lantern-Garden-Designer_JR1"))
        self.assertEqual((group, where.status), (TITLE_MATCH, PASS))

    def test_avature_needs_the_job_page(self):
        job, group, where = judge("avature", s.sitemap(
            "https://jobs.example/Careers/JobDetail/Lead-Gardens-Designer-USA/9"))
        self.assertEqual((group, where.status), (TITLE_MATCH, UNKNOWN))
        self.assertEqual(locate_after_page(job, where, read_page(s.AVATURE_PAGE), RULES).status, PASS)

    def test_successfactors(self):
        _, group, where = judge("successfactors", s.sitemap(
            "https://x.example/job/Springfield-Head-of-Orchards-IL-62701/1/"))
        self.assertEqual((group, where.status), (GLANCE, PASS))

    def test_jazzhr_elsewhere(self):
        _, group, where = judge("jazzhr", s.jazzhr(("s1", "Chief Beekeeper", "Fresno, CA")))
        self.assertEqual((group, where.status), (GLANCE, FAIL))


class Titles(unittest.TestCase):
    def test_whole_words_only(self):
        for title, group in {
            "Kindergarden": 0, "GARDEN-Lead": TITLE_MATCH, "Leadership Fellow": 0,
            "H\u00f3rticulture Owner": TITLE_MATCH, "VP, Brand": GLANCE,
            "Entry-Level Manager": 0, "Grounds Manager": GLANCE, "Garden Volunteer Lead": 0,
            "Plant  Care Partner": TITLE_MATCH, "Account Manager": 0, "Accounting Manager": GLANCE,
            "Nurse": 0,
        }.items():
            with self.subTest(title):
                self.assertEqual(title_group(title, RULES), group)

    def test_title_match_only(self):
        self.assertEqual(title_group("Nurse Manager", RULES, groups=1), 0)
        self.assertEqual(title_group("Garden Manager", RULES, groups=1), TITLE_MATCH)


class Places(unittest.TestCase):
    def test_reading_a_town(self):
        self.assertEqual(read_place("Winston-Salem, nc").label, "Winston-Salem, NC")
        self.assertEqual(read_place(" St. Paul ,MN").state, "Minnesota")
        for text in ("Springfield", "Springfield, Illinois", "Springfield, ZZ", ", IL", ""):
            with self.subTest(text):
                self.assertIsNone(read_place(text))


class Locations(unittest.TestCase):
    def check(self, status, *places, title="Director", **kwargs):
        with self.subTest(places=places, title=title, **kwargs):
            found = locate(title, list(places), places=RULES.places, **kwargs)
            self.assertEqual(found.status, status, found)

    def test_your_towns(self):
        self.check(PASS, "Springfield, Illinois, United States")
        self.check(PASS, "Mt. Vernon, IL 62864")
        self.check(PASS, "OFallon, IL")
        self.check(PASS, "Boston, MA", "North Springfield, IL")
        self.check(FAIL, "Springfield, MO")
        self.check(FAIL, "Springfield, Missouri")
        self.check(FAIL, "Aurora, CO")
        self.check(FAIL, "Peoria, IL")

    def test_a_town_in_virginia_is_not_in_west_virginia(self):
        towns = (read_place("Springfield, VA"),)
        self.assertEqual(locate("Lead", ["Springfield, West Virginia"], places=towns).status, FAIL)
        self.assertEqual(locate("Lead", ["Springfield, Virginia"], places=towns).show, "Springfield, VA")

    def test_no_towns_leaves_remote_only(self):
        self.assertEqual(locate("Lead", ["Springfield, IL"], places=()).status, FAIL)
        self.assertEqual(locate("Lead", ["Remote, US"], places=()).status, PASS)

    def test_state_before_the_city(self):
        self.check(PASS, "IL Springfield 100 Main Street")
        self.check(PASS, "Boston, MA; Illinois - North Springfield")
        self.check(FAIL, "MO Springfield 100 Main Street")
        self.check(FAIL, "Peoria, IL, Springfield, MO")
        self.check(FAIL, "IL Peoria 1 Springfield Highway")

    def test_remote(self):
        self.check(PASS, "Remote")
        self.check(PASS, "Remote - Texas")
        self.check(PASS, "Remote, US or Canada")
        self.check(PASS, "Remote; Toronto, ON, Canada; Austin, TX")
        self.check(PASS, "Remote - New Mexico")
        self.check(PASS, "Remote (Lebanon, PA)")
        self.check(PASS, "Remote - New England")
        self.check(PASS, "Atlanta, GA", remote="Remote")
        self.check(FAIL, "Atlanta, GA", remote="Hybrid")
        self.check(FAIL, "Remote - EMEA")
        self.check(FAIL, "Remote, UK")
        self.check(FAIL, "Remote", country="India")
        self.check(FAIL, "Remote", country="Fiji")            # a country the list of names doesn't have
        self.check(FAIL, "Bangalore", remote="Remote")
        self.check(FAIL, "Perth, WA, Australia", remote="Remote")

    def test_distributed_is_not_remote(self):
        self.check(FAIL, "Newark, NJ", title="Director, Distributed Computing")

    def test_united_states_alone(self):
        self.check(PASS, "United States")
        self.check(PASS, "U.S.")
        self.check(FAIL, "Dallas, Texas, United States")

    def test_no_location(self):
        self.check(UNKNOWN)
        self.check(UNKNOWN, "Multiple Locations")
        self.check(UNKNOWN, "Hybrid")
        self.check(PASS, title="Garden Planner (Remote)")

    def test_city_without_state(self):
        self.check(UNKNOWN, "Springfield", city_only=True)
        self.check(FAIL, "Denver", city_only=True)
        self.check(PASS, "Mclean", title="Manager (Remote-Eligible)", city_only=True)

    def after(self, page, *places, city_only=False):
        job = READERS["avature"](s.sitemap("https://x.example/JobDetail/Director/1"), ReadContext("x"))[0]
        job.locations, job.city_only = list(places), city_only
        return locate_after_page(job, locate_job(job, RULES), page, RULES)

    def test_after_the_job_page(self):
        self.assertEqual(self.after(None).show, "Location not stated")
        self.assertEqual(self.after(read_page(s.BROKEN_PAGE)).show, "Location not stated")
        self.assertEqual(self.after(read_page(s.posting_page(city="Pune", region="MH", country="IN"))).status, FAIL)
        self.assertEqual(self.after(read_page(s.posting_page(remote=True, city="Austin", region="TX"))).status, PASS)

    def test_avature_pages(self):
        for page, status in ((s.avature_page("United States", "Texas", "United States"), PASS),
                             (s.avature_page("United States", "Texas"), FAIL),
                             (s.avature_page("India", "Maharashtra", "India"), FAIL),
                             (s.avature_page("Israel"), FAIL)):
            self.assertEqual(self.after(read_page(page)).status, status, page)

    def test_successfactors_pages(self):
        self.assertEqual(self.after(read_page(s.labeled_page("Lead", "Cedar Falls"))).status, FAIL)
        self.assertEqual(self.after(read_page(s.labeled_page("Lead", "Springfield"))).show,
                         "Springfield (state not stated)")
        self.assertEqual(self.after(read_page(s.labeled_page("Lead", "Novi, MI", "Remote"))).status, PASS)
        self.assertEqual(self.after(read_page(s.labeled_page("Lead", "Pune, India", "Remote"))).status, FAIL)
        self.assertEqual(self.after(read_page(s.marked_page("Lead", "Uppsala", "", "SE"))).status, FAIL)

    def test_city_without_state_after_the_job_page(self):
        missouri = read_page(s.posting_page(region="MO"))
        no_state = read_page(s.posting_page(region="", country=""))
        self.assertEqual(self.after(missouri, "Springfield", city_only=True).status, FAIL)
        for page in (no_state, None):
            found = self.after(page, "Springfield", city_only=True)
            self.assertEqual((found.status, found.show), (PASS, "Springfield (state not stated)"))

    def test_whole_place_in_the_street_field(self):
        def street(text):
            return self.after(read_page(s.street_page("Lead", text)))

        for place in ("Velkany, SK, 999 01", "Lindhaven 2, NL, 9999 ZZ", "S\u00f8vik, NO, 9990", "Elmbrook, MI, US, 48999"):
            self.assertEqual(street(place).status, FAIL, place)
        for place in ("Aurora, IL, 62999", "Aurora, IL, US, 62999", "Springfield, IL"):
            self.assertIn(", IL", street(place).show, place)
        # A real street, or no text at all, says nothing about the city.
        for place in ("100 Main Street", "Main Street", "1 Orchard Drive, Aurora", ""):
            self.assertEqual(street(place).show, "Location not stated", place)

    def test_your_town_with_a_country_but_no_state_is_kept(self):
        for place, show in (("Springfield, US, 62701", "Springfield (state not stated)"),
                            ("Springfield, US", "Springfield (state not stated)"),
                            ("Springfield, USA", "Location not stated")):    # not read as a place
            found = self.after(read_page(s.street_page("Lead", place)))
            self.assertEqual((found.status, found.show), (PASS, show), place)
        self.assertEqual(self.after(read_page(s.posting_page(region="", country="United States"))).show,
                         "Springfield (state not stated)")
        self.assertEqual(self.after(read_page(s.posting_page(region="MO", country="US"))).status, FAIL)
        self.assertEqual(self.after(read_page(s.posting_page(city="Dallas", region="", country="US"))).status, FAIL)

    def test_country_and_state_before_the_city(self):
        for text in ("US, IL, Springfield", "US-IL-Springfield", "United States, Illinois, Springfield",
                     "USA - IL - Springfield", "Boston, MA; US-IL-Springfield"):
            with self.subTest(text):
                found = locate("Director", [text], places=RULES.places)
                self.assertEqual((found.status, found.show), (PASS, "Springfield, IL"))
        for text in ("US, MO, Springfield", "US-MO-Springfield", "United States, Missouri, Springfield",
                     "US, IL, Peoria", "US, IL, Peoria, Springfield Highway"):
            self.check(FAIL, text)

    def test_country_first_in_any_state(self):
        towns = (read_place("Springfield, VA"), read_place("Springfield, MO"))
        for text, show in (("US, VA, Springfield", "Springfield, VA"), ("USA-Virginia-Springfield", "Springfield, VA"),
                           ("US, MO, Springfield", "Springfield, MO"), ("US, IL, Springfield", None),
                           ("US, West Virginia, Springfield", None)):
            with self.subTest(text):
                found = locate("Lead", [text], places=towns)
                self.assertEqual((found.status, found.show), (PASS, show) if show else (FAIL, text))

    def test_your_town_without_a_state_in_any_list(self):
        for text in ("Springfield", "Springfield, US", "Springfield, United States", "Springfield, US, 62701",
                     "Mt. Vernon, USA"):
            self.check(UNKNOWN, text)
        self.check(UNKNOWN, "Dallas, TX", "Springfield, US")
        for text in ("Springfield, MO", "Springfield, MO, US", "Springfield, Canada", "Dallas, US", "Dallas",
                     "Columbus, US", "Springfield Heights, US"):
            self.check(FAIL, text)

    def test_a_town_whose_name_ends_like_the_country_stays_whole(self):
        towns = (read_place("Columbus, OH"), read_place("Colum, OH"))
        self.assertEqual(locate("Lead", ["Columbus"], places=towns).status, UNKNOWN)
        self.assertEqual(locate("Lead", ["Columbus"], places=towns[1:]).status, FAIL)

    def test_list_without_a_state_is_settled_by_the_job_page(self):
        for text in ("Springfield", "Springfield, US"):
            with self.subTest(text):
                settled = lambda **page: self.after(read_page(s.posting_page(**page)), text)
                self.assertEqual(settled().show, "Springfield, IL")
                self.assertEqual(settled(region="MO").status, FAIL)
                self.assertEqual(settled(region="", country="US").show, "Springfield (state not stated)")
                self.assertEqual(settled(region="", country="").show, f"{text} (state not stated)")
                self.assertEqual(self.after(None, text).show, f"{text} (state not stated)")


if __name__ == "__main__":
    unittest.main()
