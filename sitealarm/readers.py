"""One reader per hiring system. Each turns a fetched list into Jobs.

An empty list returns []. A page that isn't what the reader expects raises ParseError.
Nothing here touches the network, and nothing trusts what the page says.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from urllib.parse import unquote, urljoin, urlsplit

from .html_tree import Node, parse_html
from .jobpage import find_pay
from .places import STATES, Place, longest_first
from .text import clean, unslug, words


class ParseError(ValueError):
    pass


@dataclass
class Job:
    job_id: str
    title: str
    url: str                              # shown in the notice
    page_url: str = ""                    # read for missing facts; "" means never
    locations: list[str] = field(default_factory=list)
    city_only: bool = False               # the list gives a city but no state
    remote: str = ""                      # the list's own remote field, as written
    country: str = ""
    posted: str = ""                      # an ISO date or time, or the site's own words
    pay: str = ""


@dataclass(frozen=True)
class ReadContext:
    list_url: str
    job_link: str = ""                    # optional pattern with {id}
    places: tuple[Place, ...] = ()        # your towns, for run-together addresses


# --- shared helpers ---------------------------------------------------------

def _text(body: bytes) -> str:
    return body.decode("utf-8-sig", errors="replace")


def _json(body: bytes):
    try:
        return json.loads(_text(body))
    except (ValueError, RecursionError) as exc:
        raise ParseError(f"not valid JSON: {type(exc).__name__}") from None


def _json_after(text: str, pattern: str):
    """The JSON object assigned in a page's script, such as window.pageData = {...};"""
    match = re.search(pattern, text)
    if not match:
        raise ParseError("the page's data block is missing")
    try:
        return json.JSONDecoder().raw_decode(text, match.end())[0]
    except (ValueError, RecursionError):
        raise ParseError("the page's data block isn't valid JSON") from None


def _list_at(data, *keys) -> list:
    for key in keys:
        if not isinstance(data, dict) or key not in data:
            raise ParseError(f"'{keys[-1]}' is missing from the data")
        data = data[key]
    if not isinstance(data, list):
        raise ParseError(f"'{keys[-1]}' isn't a list")
    return data


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _strings(value) -> list[str]:
    items = value if isinstance(value, list) else [value]
    return [clean(item, 5000) for item in items if isinstance(item, (str, int)) and clean(item)]


def _need(job_id, title) -> tuple[str, str]:
    """Cleaned ID and title. _finish() deals with a job that lacks either."""
    return clean(job_id, 200), clean(title)


def _link(context: ReadContext, job_id: str, fallback: str) -> str:
    return context.job_link.replace("{id}", job_id) if context.job_link else fallback


def _finish(jobs: list[Job]) -> list[Job]:
    """One entry per ID. A stray entry without an ID or title is skipped, but if more
    than 1 in 10 lack one, the format has probably changed."""
    good = [job for job in jobs if job.job_id and job.title]
    if (len(jobs) - len(good)) * 10 > len(jobs):
        raise ParseError(f"{len(jobs) - len(good)} of {len(jobs)} jobs have no ID or title")
    seen = {}
    for job in good:
        seen.setdefault(job.job_id, job)
    return list(seen.values())


def _xml(body: bytes) -> ET.Element:
    if b"<!DOCTYPE" in body[:2000] or b"<!ENTITY" in body:
        raise ParseError("not a plain XML file")
    try:
        return ET.fromstring(body.lstrip())
    except (ET.ParseError, ValueError, LookupError) as exc:
        raise ParseError(f"not valid XML: {type(exc).__name__}") from None


def _name(element) -> str:
    return element.tag.rsplit("}", 1)[-1].lower() if isinstance(element.tag, str) else ""


def _sitemap(body: bytes) -> list[tuple[str, list[str], str]]:
    """(address, decoded path parts, lastmod) for every address in a sitemap."""
    root = _xml(body)
    if _name(root) != "urlset":
        raise ParseError(f"expected a sitemap, found <{clean(_name(root), 40)}>")
    out = []
    for entry in root:
        if _name(entry) != "url":
            continue
        fields = {_name(child): (child.text or "").strip() for child in entry}
        address = fields.get("loc", "")
        parts = [unquote(p) for p in urlsplit(address).path.split("/") if p]
        out.append((address, parts, fields.get("lastmod", "")))
    return out


def _after(parts: list[str], name: str) -> list[str] | None:
    lowered = [p.casefold() for p in parts]
    return parts[lowered.index(name) + 1:] if name in lowered else None


# --- JSON feeds -------------------------------------------------------------

def greenhouse(body: bytes, context: ReadContext) -> list[Job]:
    jobs = []
    for item in _list_at(_json(body), "jobs"):
        item = _dict(item)
        job_id, title = _need(item.get("id"), item.get("title"))
        jobs.append(Job(
            job_id, title, clean(item.get("absolute_url"), 500) or context.list_url,
            page_url=f"{context.list_url}/{job_id}?pay_transparency=true",
            locations=_strings(_dict(item.get("location")).get("name")),
            posted=clean(item.get("first_published"))))
    return _finish(jobs)


def ashby(body: bytes, context: ReadContext) -> list[Job]:
    jobs = []
    for item in _list_at(_json(body), "jobs"):
        item = _dict(item)
        job_id, title = _need(item.get("id"), item.get("title"))
        others = item.get("secondaryLocations")
        places = _strings(item.get("location")) + [
            place for other in (others if isinstance(others, list) else [])
            for place in _strings(_dict(other).get("location"))]
        jobs.append(Job(
            job_id, title, clean(item.get("jobUrl"), 500) or context.list_url,
            locations=places, remote=clean(item.get("workplaceType")),   # not isRemote
            posted=clean(item.get("publishedAt")),
            pay=find_pay(str(item.get("descriptionPlain") or ""))))
    return _finish(jobs)


# --- JSON inside a page -----------------------------------------------------

def paylocity(body: bytes, context: ReadContext) -> list[Job]:
    data = _json_after(_text(body), r"window\.pageData\s*=\s*(?=\{)")
    jobs = []
    for item in _list_at(data, "Jobs"):
        item = _dict(item)
        job_id, title = _need(item.get("JobId"), item.get("JobTitle"))
        place = _dict(item.get("JobLocation"))
        city, state = clean(place.get("City")), clean(place.get("State"))
        where = ", ".join(p for p in (city, state) if p) or clean(item.get("LocationName"))
        link = _link(context, job_id, "")
        jobs.append(Job(
            job_id, title, link or context.list_url, page_url=link,
            locations=[where] if where else [],
            remote="Remote" if item.get("IsRemote") is True else "",
            posted=clean(item.get("PublishedDate"))))
    return _finish(jobs)


def _workday_page(item: dict) -> str:
    """Some Phenom lists give each job's Workday "apply" address; the job itself is one step
    up. It's for you to click. The alarm never opens it."""
    address = clean(item.get("applyUrl"), 500)
    match = re.fullmatch(r"(https://[a-z0-9-]+(?:\.[a-z0-9-]+)*\.myworkdayjobs\.com/[^?#\s]+)/apply", address)
    return match.group(1) if match else ""


def phenom(body: bytes, context: ReadContext) -> list[Job]:
    data = _json_after(_text(body), r"phApp\.ddo\s*=\s*(?=\{)")
    jobs = []
    for item in _list_at(data, "eagerLoadRefineSearch", "data", "jobs"):
        item = _dict(item)
        job_id, title = _need(item.get("jobId"), item.get("title"))
        jobs.append(Job(
            job_id, title, _link(context, job_id, _workday_page(item) or context.list_url),
            locations=_strings(item.get("multi_location") or item.get("location")),
            remote=clean(item.get("RemoteType")), country=clean(item.get("country")),
            posted=clean(item.get("postedDate"))))
    return _finish(jobs)


# --- web pages --------------------------------------------------------------

def _href(node: Node, context: ReadContext) -> str:
    return urljoin(context.list_url, node.attrs.get("href", "").strip().replace(" ", "%20"))


def _apply_code(address: str) -> str:
    match = re.search(r"/apply/([^/?#]+)", urlsplit(address).path)
    code = unquote(match.group(1)) if match else ""
    return "" if code.casefold() in ("", "jobs") else code


def jazzhr(body: bytes, context: ReadContext) -> list[Job]:
    text = _text(body)
    jobs = {}
    for link in parse_html(text).nodes("a"):
        address = _href(link, context)
        code, title = _apply_code(address), clean(link.text())
        if not code or not title or code in jobs:
            continue
        item = link.ancestor("li")
        jobs[code] = Job(code, title, address, page_url=address,
                         locations=_jazzhr_place(item, link) if item else [])
    if not jobs and not re.search(r"resumator|jazzhr|applytojob", text, re.I):
        raise ParseError("no job links, and it doesn't look like a JazzHR page")
    return list(jobs.values())


def _jazzhr_place(item: Node, link: Node) -> list[str]:
    after, started, icons = [], False, False
    marker = ""
    skip = set(map(id, link.walk()))
    for piece in item.walk():
        if piece is link:
            started = True
        elif isinstance(piece, Node):
            if any(c.startswith("fa-") for c in piece.classes):
                icons, marker = True, " ".join(piece.classes)
        elif started and id(piece) not in skip and piece.strip():
            after.append((marker, clean(piece)))
    if icons:                             # labeled by icon: take only the map pin's text
        after = [pair for pair in after if "fa-map" in pair[0] or "fa-location" in pair[0]]
    return [after[0][1]] if after else []


def jazzhr_widget(body: bytes, context: ReadContext) -> list[Job]:
    """An employer's own page with JazzHR's job widget on it."""
    text = _text(body)
    jobs, title, place, in_place = [], "", "", False
    waiting = 0
    for piece in parse_html(text).walk():
        if isinstance(piece, Node):
            classes = piece.classes
            if "resumator-job-title" in classes:
                title, place, waiting = clean(piece.text()), "", waiting + 1
            elif "resumator-job-link" in classes:
                code = _apply_code(_href(piece, context))
                if not code or not title:
                    raise ParseError("a job link has no ID or no title")
                jobs.append(Job(code, title, _href(piece, context),
                                page_url=_href(piece, context),
                                locations=[place] if place else []))
                title, waiting = "", waiting - 1
            if "resumator-job-location" in classes:
                in_place = True
            elif any(c.startswith("resumator-") for c in classes):
                in_place = False
        elif in_place and piece.strip():
            value = clean(re.sub(r"^\s*locations?\s*:?\s*", "", piece, flags=re.I))
            if value and not place:
                place = value
    if waiting:
        raise ParseError("a job title has no link")
    if not jobs and "resumator" not in text.casefold():
        raise ParseError("the job widget is missing")
    return _finish(jobs)


def yello(body: bytes, context: ReadContext) -> list[Job]:
    text = _text(body)
    jobs, spans, current = [], [], None

    def finish():
        if current is not None:
            if len(spans) >= 3 and spans[2]:
                current.locations = [spans[2]]
            jobs.append(current)

    for node in parse_html(text).nodes():
        if node.tag == "a" and "search-results__req_title" in node.classes:
            finish()
            address = _href(node, context)
            match = re.search(r"/jobs/([^/?#]+)", urlsplit(address).path)
            job_id, title = _need(match.group(1) if match else "", node.text())
            current, spans = Job(job_id, title, address, page_url=address), []
        elif current is not None and "search-results__post-time" in node.classes:
            current.posted = clean(node.text())
        elif current is not None and node.tag == "span":
            spans.append(clean(node.text(), 5000))
    finish()
    if not jobs and "search-results" not in text:
        raise ParseError("the job list is missing")
    return _finish(jobs)


# --- sitemaps and RSS -------------------------------------------------------

def avature(body: bytes, context: ReadContext) -> list[Job]:
    jobs = []
    for address, parts, lastmod in _sitemap(body):
        rest = _after(parts, "jobdetail")
        if not rest:
            continue
        job_id, title = _need(rest[-1], unslug(rest[-2] if len(rest) > 1 else rest[-1]))
        jobs.append(Job(job_id, title, address, page_url=address, posted=clean(lastmod)))
    return _finish(jobs)


def radancy(body: bytes, context: ReadContext) -> list[Job]:
    jobs = []
    for address, parts, _ in _sitemap(body):
        rest = _after(parts, "job")
        if not rest or len(rest) != 4:    # /category/ and other pages
            continue
        job_id, title = _need(rest[3], unslug(rest[1]))
        jobs.append(Job(job_id, title, address, page_url=address,
                        locations=[unslug(rest[0]).title()], city_only=True))
    return _finish(jobs)


def successfactors(body: bytes, context: ReadContext) -> list[Job]:
    jobs = []
    for address, parts, _ in _sitemap(body):
        rest = _after(parts, "job")
        if not rest or len(rest) < 2 or not rest[-1].isdigit():
            continue
        title, places = _split_run_together(rest[-2], context.places)
        job_id, title = _need(rest[-1], title)
        jobs.append(Job(job_id, title, address, page_url=address, locations=places))
    return _finish(jobs)


_ZIPS_FROM_0 = {"CT", "MA", "ME", "NH", "NJ", "RI", "VT"}      # some lists drop the 0: RI 2852


def _split_run_together(slug: str, places) -> tuple[str, list[str]]:
    """'Springfield-Head-Gardener-IL-62701' -> ('Head Gardener', ['Springfield, IL']).
    The city and title aren't separated, so only one of your towns is split off."""
    text = unslug(slug)
    match = re.search(r"\s([A-Z]{2})\s(\d{4,5})(?:\s\d{4})?$", text)
    if not match or match.group(1) not in STATES \
            or len(match.group(2)) == 4 and match.group(1) not in _ZIPS_FROM_0:
        return text, []
    state, text = match.group(1), text[:match.start()]
    for place in longest_first(p for p in places if p.code == state):
        count = len(words(place.city).split())
        pieces = text.split()
        if len(pieces) > count and words(" ".join(pieces[:count])) == words(place.city):
            return " ".join(pieces[count:]), [place.label]
    return text, [state]


def workday(body: bytes, context: ReadContext) -> list[Job]:
    jobs = []
    for address, parts, _ in _sitemap(body):
        rest = _after(parts, "job")
        if not rest or "_" not in rest[-1]:
            continue
        slug, job_id = rest[-1].rsplit("_", 1)
        job_id, title = _need(job_id, unslug(slug))
        jobs.append(Job(job_id, title, address, page_url=address,
                        locations=[unslug(rest[0])] if len(rest) > 1 else []))
    return _finish(jobs)


_RANDOM_CODE = re.compile(r"-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$", re.I)


def career_pages(body: bytes, context: ReadContext) -> list[Job]:
    """/jobs/<title>-<city>-<state>-united-states, sometimes with a random code on the
    end. The whole last part is the ID unless there's a number after it."""
    jobs = []
    for address, parts, _ in _sitemap(body):
        rest = _after(parts, "jobs")
        if not rest or rest[0].casefold() == "search":
            continue
        numbered = [p for p in rest if re.fullmatch(r"[A-Za-z]{0,4}-?\d+", p)]
        named = [p for p in rest if p not in numbered]
        job_id = numbered[-1] if numbered else rest[-1]
        text = unslug(" ".join(_RANDOM_CODE.sub("", p) for p in named))
        title, where = _split_ending(text, context.places)
        job_id, title = _need(job_id, title)
        jobs.append(Job(job_id, title, address, page_url=address, locations=where))
    return _finish(jobs)


def _split_ending(text: str, places) -> tuple[str, list[str]]:
    """'Head Gardener Springfield Illinois United States' -> ('Head Gardener', ['Springfield, IL']).
    Another state's city can't be told from the title, so it stays there: only the state is split off."""
    pieces = text.split()

    def drop(tail: str) -> bool:
        count = len(words(tail).split())
        if len(pieces) > count and words(" ".join(pieces[-count:])) == words(tail):
            del pieces[-count:]
            return True
        return False

    country = drop("United States")
    for code, state in sorted(STATES.items(), key=lambda pair: len(pair[1]), reverse=True):
        # "Gardener in United States" isn't Indiana, so a two-letter ending has to be before
        # the country and can't be a word. If it's unclear, the job page settles it.
        if drop(state) or (country and code not in ("IN", "OR", "ME") and drop(code)):
            for place in longest_first(p for p in places if p.code == code):
                if drop(place.city):
                    return " ".join(pieces), [place.label]
            return " ".join(pieces), [code]
    return " ".join(pieces), []


def pinpoint(body: bytes, context: ReadContext) -> list[Job]:
    root = _xml(body)
    channel = next((c for c in root if _name(c) == "channel"), None)
    if _name(root) != "rss" or channel is None:
        raise ParseError("expected an RSS feed")
    jobs = []
    for item in channel:
        if _name(item) != "item":
            continue
        fields = {_name(child): (child.text or "").strip() for child in item}
        job_id, title = _need(fields.get("guid"), fields.get("title"))
        link = clean(fields.get("link"), 500)
        jobs.append(Job(job_id, title, link or context.list_url, page_url=link,
                        posted=clean(fields.get("pubdate"))))
    return _finish(jobs)


READERS = {f.__name__: f for f in (
    greenhouse, ashby, paylocity, jazzhr, jazzhr_widget, yello, phenom, avature,
    radancy, successfactors, workday, career_pages, pinpoint)}
