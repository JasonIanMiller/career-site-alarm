"""Small hand-made samples of each hiring system's pages. Every employer, job, and person
is made up, and none is copied from a real page."""

import json

# The start of a config. Tests add [[employer]] tables after it.
SETTINGS = """
[mail]
address = "sam@example.org"
server = "imap.example.org"
credential = "alarm-test"

[titles]
include = ["garden", "gardener", "gardens", "landscape", "horticulture", "plant care"]
exclude = ["intern", "internship", "assistant", "junior", "entry level", "volunteer",
           "sales", "driver", "garden center cashier", "account manager"]
glance = ["manager", "director", "head", "lead", "chief", "vp"]

[places]
include = ["Springfield, IL", "North Springfield, IL", "Mount Vernon, IL", "Mt. Vernon, IL",
           "O'Fallon, IL", "Aurora, IL"]
"""


def sitemap(*addresses, lastmod="2026-12-23"):
    rows = "".join(f"<url><loc>{a}</loc><lastmod>{lastmod}</lastmod></url>" for a in addresses)
    return ('<?xml version="1.0" encoding="UTF-8"?>'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            f"{rows}</urlset>").encode()


def greenhouse(*jobs):
    """jobs: (id, title, location)"""
    return json.dumps({"jobs": [
        {"id": i, "title": t, "location": {"name": where},
         "first_published": "2026-12-21T09:00:00-05:00", "updated_at": "2026-12-23T01:00:00-05:00",
         "absolute_url": f"https://boards.example/{i}?gh_jid={i}"}
        for i, t, where in jobs], "meta": {"total": len(jobs)}}).encode()


def ashby(*jobs):
    return json.dumps({"apiVersion": "1", "jobs": list(jobs)}).encode()


def paylocity(*jobs):
    data = {"Jobs": list(jobs), "Other": {"a": "}; tricky"}}
    return ("<html><head><title>Jobs</title><script>window.pageData = "
            + json.dumps(data) + ";</script></head><body></body></html>").encode()


def phenom(*jobs):
    data = {"siteConfig": {"x": 1}, "eagerLoadRefineSearch": {"data": {"jobs": list(jobs)}}}
    return ("<html><body><script>var phApp = phApp || {}; phApp.ddo = " + json.dumps(data)
            + "; phApp.other = {};</script></body></html>").encode()


def phenom_job(job_id, title, places=("Fresno, California, US",), remote="Onsite",
               country="United States of America"):
    return {"jobId": job_id, "title": title, "multi_location": list(places),
            "RemoteType": remote, "country": country, "postedDate": "2026-12-22T00:00:00.000+0000",
            "applyUrl": f"https://kite.wd5.myworkdayjobs.example/Careers/job/X/T_{job_id}/apply"}


def jazzhr(*jobs):
    """jobs: (code, title, place)"""
    items = "".join(
        f'<li class="list-group-item"><h3><a href="/apply/{c}/{t.replace(" ", "-")}">{t}</a></h3>'
        f'<ul class="list-inline"><li><i class="fa fa-map-marker"></i>{p}</li>'
        f'<li><i class="fa fa-sitemap"></i>Operations</li></ul></li>' for c, t, p in jobs)
    return (f'<html><head><link href="https://assets.resumator.example/a.css"></head>'
            f'<body><ul class="list-group">{items}</ul></body></html>').encode()


def widget(*jobs):
    """An employer's own page with JazzHR's widget. jobs: (code, title, place)"""
    items = "".join(
        f'<div class="resumator-job"><div class="resumator-job-title">{t}</div>'
        f'<div class="resumator-job-info"><span class="resumator-job-location">Location: </span>{p}'
        f'<span class="resumator-job-department">Department: </span>Media</div>'
        f'<a class="resumator-job-link" href="https://lantern.applytojob.example/apply/{c}/x">'
        f'+ View details</a></div>' for c, t, p in jobs)
    return f'<html><body><div id="resumator-jobs">{items}</div></body></html>'.encode()


def yello(*jobs):
    """jobs: (code, title, offices, age)"""
    items = "".join(
        f'<li class="search-results__item"><a class="search-results__req_title" '
        f'href="/jobs/{c}?job_board_id=1">{t}</a><div><span>Business Services</span>'
        f'<span>R-{n}</span><span>{o}</span></div>'
        f'<div class="search-results__post-time">{age}</div></li>'
        for n, (c, t, o, age) in enumerate(jobs))
    return f'<html><body><ul class="search-results">{items}</ul></body></html>'.encode()


def rss(*jobs):
    items = "".join(
        f"<item><title>{t}</title><guid isPermaLink='false'>{g}</guid>"
        f"<link>https://willow.pinpointhq.example/en/postings/{g}</link>"
        f"<pubDate>Mon, 21 Dec 2026 14:00:00 +0000</pubDate></item>" for g, t in jobs)
    return f"<?xml version='1.0'?><rss version='2.0'><channel><title>Jobs</title>{items}</channel></rss>".encode()


def posting_page(title="Job", city="Springfield", region="IL", country="US", pay=None,
                 remote=False, extra=""):
    data = {"@context": "https://schema.org", "@type": "JobPosting", "title": title,
            "datePosted": "2026-12-20",
            "jobLocation": {"@type": "Place", "address": {
                "addressLocality": city, "addressRegion": region, "addressCountry": country}}}
    if remote:
        data["jobLocationType"] = "TELECOMMUTE"
    if pay:
        data["baseSalary"] = {"currency": "USD", "value": {
            "minValue": pay[0], "maxValue": pay[1], "unitText": "YEAR"}}
    return (f'<html><head><title>{title}</title><script type="application/ld+json">'
            f'{json.dumps(data)}</script></head><body><h1>{title}</h1><p>About the role.</p>'
            f'{extra}</body></html>').encode()


# Avature: labels and values in separate blocks.
AVATURE_PAGE = b"""<html><body><h2>Lead Gardens Designer - USA</h2>
<div class="f"><div>Country:</div><div>United States</div></div>
<div class="f"><div>State</div><div>Texas</div></div>
<div class="f"><div>This role can be based remotely</div><div>Yes</div></div>
<p>The salary range for this role is $51,500 - $68,250 per year.</p></body></html>"""


def avature_page(country, state="NA", remote_in="", heading=""):
    remote = f"<div><strong>This role can be based remotely in {remote_in}&nbsp;</strong></div>" if remote_in else ""
    return (f"<html><body><h1>Lantern</h1><h2 class='banner__text__title title'>{heading}</h2>"
            f"<div>Job Name</div><div>Lead, Gardens</div><div>Date Published</div><div>16-Dec-2026</div>"
            f"<div>Country</div><div>{country}</div><div>State</div><div>{state}</div>{remote}"
            f"<div>Description and Requirements</div></body></html>").encode()


# SuccessFactors: labeled lines, or marked fields plus a search box.
def labeled_page(title, place, workplace="Hybrid"):
    return (f'<html><body><h1><span itemprop="title">{title} </span></h1><div class="job">'
            f'<div><span>Posting Locations:  </span> <span>{place} </span></div>'
            f'<div><span>Workplace Type:  </span> <span>{workplace} </span></div>'
            f'<div>Work with teams in every location.</div></div></body></html>').encode()


def marked_page(title, city, region, country):
    return (f'<html><body><form><label>Country/Region</label><select><option>All</option>'
            f'<option>Belgium</option></select></form><h1><span itemprop="title">{title} </span></h1>'
            f'<span itemprop="jobLocation"><span itemprop="address"><meta itemprop="addressLocality" '
            f'content="{city}"><meta itemprop="addressRegion" content="{region}"><meta itemprop='
            f'"addressCountry" content="{country}"></span></span><meta itemprop="datePosted" '
            f'content="Wed Dec 16 02:01:00 UTC 2026"></body></html>').encode()


def street_page(title, street):
    """SuccessFactors again, with only the street field filled in."""
    return (f'<html><body><h1><span itemprop="title">{title} </span></h1><span itemprop="jobLocation">'
            f'<span itemprop="address"><meta itemprop="streetAddress" content="{street}"></span></span>'
            f'</body></html>').encode()


def placeless_page(title):
    """And with no place at all."""
    return (f'<html><body><h1><span itemprop="title">{title} </span></h1>'
            f'<p>The Location: you will work at our main office.</p></body></html>').encode()


def places_page(title, *places):
    """A posting with several places, as (city, state, country). Some sites write a remote role
    as a list of states plus a place whose country is "Remote"."""
    data = {"@context": "https://schema.org", "@type": "JobPosting", "title": title, "datePosted": "2026-12-23",
            "jobLocation": [{"@type": "Place", "address": {
                "addressLocality": city, "addressRegion": region, "addressCountry": country}}
                for city, region, country in places]}
    return (f'<html><head><script type="application/ld+json">{json.dumps(data)}</script></head>'
            f'<body><h1>{title}</h1></body></html>').encode()


# Served with a normal 200.
CAPTCHA_PAGE = b"""<html><head><title>Just a moment...</title></head><body>
<h1>Verify you are human</h1><p>Complete the CAPTCHA to continue.</p>
<div class="g-recaptcha" data-sitekey="x"></div></body></html>"""

BROKEN_PAGE = b"<html><body><h1>We've redesigned our site</h1><p>Welcome.</p></body></html>"
