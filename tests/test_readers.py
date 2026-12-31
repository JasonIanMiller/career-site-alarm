"""Each reader: a normal list, an empty list, and a broken page."""

import unittest

from sitealarm import jobpage
from sitealarm.places import Place
from sitealarm.readers import READERS, ParseError, ReadContext

from . import samples as s

PLACES = tuple(Place(city, "IL") for city in ("Springfield", "North Springfield", "Mount Vernon", "O'Fallon"))


def read(reader, body, url="https://jobs.example/list", **kwargs):
    return READERS[reader](body, ReadContext(url, places=PLACES, **kwargs))


EMPTY = {
    "greenhouse": s.greenhouse(), "ashby": s.ashby(), "paylocity": s.paylocity(),
    "phenom": s.phenom(), "jazzhr": s.jazzhr(), "jazzhr_widget": s.widget(),
    "yello": s.yello(), "pinpoint": s.rss(), "avature": s.sitemap(), "radancy": s.sitemap(),
    "successfactors": s.sitemap(), "workday": s.sitemap(), "career_pages": s.sitemap()}


class EveryReader(unittest.TestCase):
    def test_all_13_are_covered(self):
        self.assertEqual(set(EMPTY), set(READERS))
        self.assertEqual(len(READERS), 13)

    def test_empty_list(self):
        for name, body in EMPTY.items():
            with self.subTest(name):
                self.assertEqual(read(name, body), [])

    def test_broken_page(self):
        for name in READERS:
            for label, body in {"redesign": s.BROKEN_PAGE, "nothing": b"",
                                "cut off": EMPTY[name][:len(EMPTY[name]) // 3],
                                "bytes": b"\xff\xfe\x00\x01" * 20}.items():
                with self.subTest(name, page=label), self.assertRaises(ParseError):
                    read(name, body)

    def test_sitemap_of_sitemaps_is_a_format_change(self):
        body = b'<sitemapindex xmlns="x"><sitemap><loc>https://a.example/1.xml</loc></sitemap></sitemapindex>'
        with self.assertRaises(ParseError):
            read("radancy", body)

    def test_xml_with_entities_is_refused(self):
        with self.assertRaises(ParseError):
            read("workday", b'<!DOCTYPE x [<!ENTITY a "b">]><urlset></urlset>')


class JsonReaders(unittest.TestCase):
    def test_greenhouse(self):
        url = "https://boards-api.example/v1/boards/lantern/jobs"
        job, = read("greenhouse", s.greenhouse((41, "Greenhouse Lead", "Remote, USA")), url)
        self.assertEqual((job.job_id, job.title, job.locations), ("41", "Greenhouse Lead", ["Remote, USA"]))
        self.assertTrue(job.posted.startswith("2026-12-21"))        # first_published, not updated_at
        self.assertEqual(job.page_url, url + "/41?pay_transparency=true")

    def test_greenhouse_with_most_ids_missing_is_a_format_change(self):
        with self.assertRaises(ParseError):
            read("greenhouse", b'{"jobs": [{"title": "A"}, {"title": "B", "id": 1}]}')

    def test_ashby_uses_workplace_type_not_is_remote(self):
        body = s.ashby({"id": "a1", "title": "Head of X", "location": "San Francisco", "isRemote": True,
                        "workplaceType": "Hybrid", "secondaryLocations": [{"location": "Springfield, IL"}],
                        "publishedAt": "2026-12-20T00:00:00Z", "jobUrl": "https://jobs.example/kite/a1",
                        "descriptionPlain": "Pay: $51,000 - $62,000 per year."})
        job, = read("ashby", body)
        self.assertEqual(job.remote, "Hybrid")
        self.assertEqual(job.locations, ["San Francisco", "Springfield, IL"])
        self.assertEqual(job.pay, "$51,000 - $62,000 per year")
        self.assertEqual(job.page_url, "")

    def test_paylocity(self):
        body = s.paylocity(
            {"JobId": 7, "JobTitle": "Manager; Ops {x}", "JobLocation": {"City": "Springfield", "State": "IL"},
             "LocationName": "HQ", "IsRemote": False, "PublishedDate": "2026-12-20T10:00:00-06:00"},
            {"JobId": 8, "JobTitle": "Lead", "JobLocation": None, "LocationName": "Main Office", "IsRemote": True})
        first, second = read("paylocity", body)
        self.assertEqual((first.job_id, first.locations, first.remote), ("7", ["Springfield, IL"], ""))
        self.assertEqual((second.locations, second.remote), (["Main Office"], "Remote"))
        self.assertEqual(first.url, "https://jobs.example/list")    # no link pattern was given

    def test_paylocity_link_pattern(self):
        body = s.paylocity({"JobId": 7, "JobTitle": "Lead"})
        job, = read("paylocity", body, job_link="https://jobs.example/Details/{id}")
        self.assertEqual(job.url, "https://jobs.example/Details/7")

    def test_phenom_never_offers_a_page_to_open(self):
        job, = read("phenom", s.phenom(s.phenom_job("2001", "Director, Plants (Remote)", remote="Hybrid")))
        self.assertEqual((job.job_id, job.remote, job.page_url), ("2001", "Hybrid", ""))
        self.assertEqual(job.locations, ["Fresno, California, US"])
        self.assertEqual(job.url, "https://jobs.example/list")      # no address it recognizes

    def test_phenom_links_to_the_workday_page(self):
        page = "https://kite-example.wd5.myworkdayjobs.com/Careers/job/X/Director--Plants_2001"
        listed = s.phenom_job("2001", "Director") | {"applyUrl": page + "/apply"}
        job, = read("phenom", s.phenom(listed))
        self.assertEqual((job.url, job.page_url), (page, ""))


class PageReaders(unittest.TestCase):
    def test_jazzhr_counts_a_job_linked_twice_once(self):
        body = s.jazzhr(("Ab12Cd34Ef", "Garden Planner (Remote)", "Atlanta, GA"),
                        ("Ab12Cd34Ef", "Garden Planner (Remote)", "Atlanta, GA"),
                        ("Zz99", "Analyst", "Springfield, IL"))
        jobs = read("jazzhr", body, "https://pine.applytojob.example/apply")
        self.assertEqual([j.job_id for j in jobs], ["Ab12Cd34Ef", "Zz99"])
        self.assertEqual(jobs[0].locations, ["Atlanta, GA"])
        self.assertTrue(jobs[0].url.startswith("https://pine.applytojob.example/apply/Ab12Cd34Ef/"))

    def test_jazzhr_department_is_not_a_place(self):
        body = (b'<div class="resumator"><li><a href="/apply/x1/a">Lead</a>'
                b'<ul><li><i class="fa fa-sitemap"></i>Finance</li></ul></li></div>')
        self.assertEqual(read("jazzhr", body)[0].locations, [])

    def test_widget_title_is_not_the_link_text(self):
        jobs = read("jazzhr_widget", s.widget(("c1", "Garden Director", "Remote"), ("c2", "Lead", "New York, NY")))
        self.assertEqual([(j.job_id, j.title, j.locations) for j in jobs],
                         [("c1", "Garden Director", ["Remote"]), ("c2", "Lead", ["New York, NY"])])

    def test_widget_link_with_spaces(self):
        body = s.widget(("c1", "Lead", "Remote")).replace(b"/c1/x", b"/c1/Lead?source=Our Page")
        self.assertTrue(read("jazzhr_widget", body)[0].url.endswith("/c1/Lead?source=Our%20Page"))

    def test_yello_reads_every_office(self):
        offices = "Austin, TX, Boston, MA, Springfield, IL, Chicago, IL"
        job, = read("yello", s.yello(("aB_1-x", "Senior Manager", offices, "4d")))
        self.assertEqual((job.job_id, job.locations, job.posted), ("aB_1-x", [offices], "4d"))


class SitemapReaders(unittest.TestCase):
    def test_avature(self):
        body = s.sitemap("https://jobs.example/Careers/JobDetail/Lead-Gardens-Designer-USA/12345",
                         "https://jobs.example/Careers/SearchJobs")
        job, = read("avature", body)
        self.assertEqual((job.job_id, job.title, job.locations, job.posted),
                         ("12345", "Lead Gardens Designer USA", [], "2026-12-23"))

    def test_radancy(self):
        body = s.sitemap("https://jobs.example/job/springfield/director-city-parks/42/900",
                         "https://jobs.example/category/parks-jobs/42/1/1")
        job, = read("radancy", body)
        self.assertEqual((job.job_id, job.title, job.locations, job.city_only, job.posted),
                         ("900", "director city parks", ["Springfield"], True, ""))

    def test_successfactors(self):
        body = s.sitemap("https://jobs.example/job/Springfield-Head-of-Orchards-IL-62701/111/",
                         "https://jobs.example/job/Uppsala-Garden-Planner/222/",
                         "https://jobs.example/job/Trenton-Lead-Buyer-NJ-08601/333/",
                         "https://jobs.example/job/Springfield-Lead-Buyer-MO-65801/444/",
                         "https://jobs.example/go/All-Jobs/555/")
        jobs = read("successfactors", body)
        self.assertEqual([(j.job_id, j.title, j.locations) for j in jobs],
                         [("111", "Head of Orchards", ["Springfield, IL"]),
                          ("222", "Uppsala Garden Planner", []),
                          ("333", "Trenton Lead Buyer", ["NJ"]),
                          ("444", "Springfield Lead Buyer", ["MO"])])

    def test_successfactors_zip_without_its_0(self):
        body = s.sitemap("https://x.example/job/Newport-Plant-Lead-RI-2840/5/",
                         "https://x.example/job/Perth-Plant-Lead-WA-6000/6/")
        self.assertEqual([j.locations for j in read("successfactors", body)], [["RI"], []])

    def test_successfactors_longest_place_wins(self):
        body = s.sitemap("https://x.example/job/North-Springfield-Plant-Lead-IL-62702/5/")
        self.assertEqual(read("successfactors", body)[0].locations, ["North Springfield, IL"])

    def test_workday(self):
        body = s.sitemap("https://kite.example/careers/job/Springfield-IL/Garden-Designer_JR0012345-1")
        job, = read("workday", body)
        self.assertEqual((job.job_id, job.title, job.locations),
                         ("JR0012345-1", "Garden Designer", ["Springfield IL"]))

    def test_career_pages(self):
        body = s.sitemap("https://parks.example/jobs/garden-planner-springfield-illinois/5501",
                         "https://parks.example/jobs/nurse-peoria-il-united-states/5502",
                         "https://parks.example/jobs/search?query=x",
                         "https://parks.example/about")
        jobs = read("career_pages", body)
        self.assertEqual([(j.job_id, j.locations) for j in jobs],
                         [("5501", ["Springfield, IL"]), ("5502", ["IL"])])

    def test_career_pages_title_without_the_place(self):
        base = "https://parks.example/jobs/"
        body = s.sitemap(
            base + "garden-planner-springfield-illinois-united-states",
            base + "city-garden-planner-north-springfield-illinois-united-states-0123abcd-0123-4567-89ab-0123456789ab",
            base + "garden-planner-springfield-west-virginia-united-states",
            base + "garden-supervisor",
            base + "gardener-in-united-states")
        self.assertEqual([(j.title, j.locations) for j in read("career_pages", body)],
                         [("garden planner", ["Springfield, IL"]),
                          ("city garden planner", ["North Springfield, IL"]),
                          ("garden planner springfield", ["WV"]),
                          ("garden supervisor", []),
                          ("gardener in", [])])                       # "in" isn't Indiana

    def test_pinpoint(self):
        job, = read("pinpoint", s.rss(("g-1", "Director, Quality &amp; Safety")))
        self.assertEqual((job.job_id, job.title, job.locations), ("g-1", "Director, Quality & Safety", []))

    def test_one_stray_address_does_not_break_a_long_list(self):
        good = [f"https://jobs.example/Careers/JobDetail/Lead-{n}/{n}" for n in range(20)]
        body = s.sitemap(*good, "https://jobs.example/Careers/JobDetail/-/99")
        self.assertEqual(len(read("avature", body)), 20)


class JobPages(unittest.TestCase):
    def test_posting_block(self):
        facts = jobpage.read_page(s.posting_page("Head of Orchards", pay=(61000, 73500)))
        self.assertEqual((facts.locations, facts.pay, facts.posted, facts.title),
                         (["Springfield, IL, US"], "$61,000 - $73,500 per year", "2026-12-20", "Head of Orchards"))

    def test_avature_labeled_fields(self):
        facts = jobpage.read_page(s.AVATURE_PAGE)
        self.assertEqual((facts.locations, facts.remote, facts.pay),
                         (["Texas, United States"], True, "$51,500 - $68,250 per year"))

    def test_avature_remote_line_names_the_country(self):
        facts = jobpage.read_page(s.avature_page("United States", "Texas", "United States"))
        self.assertEqual((facts.locations, facts.remote, facts.title),
                         (["Remote, United States", "Texas, United States"], True, "Lead, Gardens"))
        facts = jobpage.read_page(s.avature_page("United States"))
        self.assertEqual((facts.locations, facts.remote), (["United States"], False))
        self.assertEqual(facts.posted, "16-Dec-2026")

    def test_avature_heading_beats_the_internal_name(self):
        self.assertEqual(jobpage.read_page(s.avature_page("India", heading="Orchard Manager - USA")).title,
                         "Orchard Manager - USA")

    def test_labeled_lines(self):
        facts = jobpage.read_page(s.labeled_page("Lead (C++)", "Wellington, New Zealand"))
        self.assertEqual((facts.locations, facts.remote, facts.title),
                         (["Wellington, New Zealand"], False, "Lead (C++)"))
        self.assertTrue(jobpage.read_page(s.labeled_page("Lead", "Novi", workplace="Remote")).remote)

    def test_marked_fields_not_the_search_box(self):
        facts = jobpage.read_page(s.marked_page("Head of Orchards", "Springfield", "IL", "US"))
        self.assertEqual((facts.locations, facts.posted, facts.title),
                         (["Springfield, IL, US"], "Wed Dec 16 02:01:00 UTC 2026", "Head of Orchards"))
        self.assertEqual(jobpage.read_page(b"<label>Country/Region</label><p>All</p>").locations, [])

    def test_whole_place_in_the_street_field(self):
        self.assertEqual(jobpage.read_page(s.street_page("Lead", "Velkany, SK, 999 01")).locations,
                         ["Velkany, SK, 999 01"])
        self.assertEqual(jobpage.read_page(s.street_page("Lead", "100 Main Street")).locations, [])

    def test_place_from_a_run_together_address(self):
        for address, title, place in (
                ("Velkany Garden Planner ParksPaths", "Garden Planner - Parks/Paths", "Velkany"),
                ("Velkany Head of Orchards (XYZ) 999 01", "Head of Orchards (XYZ)", "Velkany, 999 01"),
                ("Lindhaven 2 Seed Manager Moss & Fern 9999 ZZ", "Seed Manager Moss & Fern", "Lindhaven 2, 9999 ZZ"),
                ("Vila N\u00e9rida Director, Orchards QX 99999 010", "Director, Orchards", "Vila N\u00e9rida, QX 99999 010"),
                # Not clear-cut, so no place:
                ("Head of Orchards", "Head of Orchards", ""),                      # no city in it
                ("Head of Orchards 62701", "Head of Orchards", ""),                # a postcode alone
                ("Multi Site Gardener", "Site Gardener", ""),                      # part of the job's name
                ("Senior Garden Planner", "Garden Planner", ""),
                ("Home Based Orchard Planner", "Orchard Planner", ""),
                ("Work From Home Garden Planner", "Garden Planner", ""),
                *((f"{word} Garden Planner", "Garden Planner", "") for word in (
                    "Head", "Chief", "Group", "Interim", "Acting", "Technical", "Digital", "Business",
                    "Corporate", "Commercial", "Strategic", "National", "Nationwide", "International",
                    "Telework", "Telecommute")),
                ("Velkany Garden Planner", "Garden Lead", ""),                     # the title was changed
                ("Velkany Garden Planner", "", ""),
                ("", "Garden Planner", "")):
            with self.subTest(address):
                self.assertEqual(jobpage.place_from_address(address, title), place)

    def test_greenhouse_single_job(self):
        body = (b'{"title": "Lead", "location": {"name": "Remote, USA"}, "content": "&lt;p&gt;Hi&lt;/p&gt;",'
                b'"pay_input_ranges": [{"min_cents": 5200000, "max_cents": 6105050, "currency_type": "USD"}]}')
        facts = jobpage.read_greenhouse(body)
        self.assertEqual((facts.locations, facts.pay), (["Remote, USA"], "$52,000 - $61,050.50"))

    def test_greenhouse_pay_in_the_text(self):
        body = b'{"content": "&lt;p&gt;Base: $52K &amp;ndash; $61K&lt;/p&gt;"}'
        self.assertEqual(jobpage.read_greenhouse(body).pay, "$52K \u2013 $61K")

    def test_pay_ignores_company_figures(self):
        self.assertEqual(jobpage.find_pay("We grew from $5M to $10M and $2 billion - $3 billion."), "")
        self.assertEqual(jobpage.find_pay("Pay is $21.50 - $26.25 per hour, plus bonus."), "$21.50 - $26.25 per hour")

    def test_nonsense_pages_give_no_facts(self):
        for body in (b"", b"\xff\x00", s.BROKEN_PAGE, b'<script type="application/ld+json">{bad</script>'):
            facts = jobpage.read_page(body)
            self.assertEqual((facts.locations, facts.pay), ([], ""))
            self.assertEqual(jobpage.read_greenhouse(body).locations, [])

    def test_deeply_nested_page_does_not_crash(self):
        jobpage.read_page(b"<div>" * 20000 + b"x")


if __name__ == "__main__":
    unittest.main()
