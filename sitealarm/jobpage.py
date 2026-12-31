"""Facts from one job page: location, remote, pay, posting date.

Reads Greenhouse's documented single-job feed, a page's JobPosting data block, and
labeled fields such as Country, State, and "can be based remotely".
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .html_tree import parse_html
from .text import clean, words


@dataclass
class PageFacts:
    locations: list[str] = field(default_factory=list)
    remote: bool = False
    pay: str = ""
    posted: str = ""
    title: str = ""


# --- pay --------------------------------------------------------------------

_AMOUNT = (r"\$\s?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s?[kK]?(?!\w|[,.]\d)"
           r"(?!\s?(?:[mM]illion|[bB]illion|MM?\b|B\b))")
_PAY_RANGE = re.compile(
    _AMOUNT + r"(?:\s?USD)?\s?(?:-|\u2013|\u2014|to|and)\s?(?:USD\s?)?"
    + _AMOUNT.replace(r"\$\s?", r"\$?\s?", 1)
    + r"(?:\s?USD)?(?:\s?(?:per|/|an|a)\s?(?:year|yr|annum|hour|hr)\b|\s(?:annually|hourly)\b)?")


def find_pay(text: str) -> str:
    """The first dollar range written in the text, as written, or ''."""
    match = _PAY_RANGE.search(" ".join(text.split()))
    return clean(match.group(0), 80) if match else ""


def _money(low, high, currency: str, unit: str) -> str:
    def number(value):
        try:
            value = float(value)
        except (TypeError, ValueError):
            return ""
        if not 0 < value < 1e9:
            return ""
        return f"{value:,.0f}" if value == int(value) else f"{value:,.2f}"

    figures = [n for n in dict.fromkeys((number(low), number(high))) if n]
    if not figures:
        return ""
    currency = clean(currency, 10).upper()
    sign = "$" if currency in ("USD", "") else ""
    text = " - ".join(sign + n for n in figures)
    if not sign:
        text += f" {currency}"
    unit = clean(unit, 20).lower()
    return f"{text} per {unit}" if unit else text


# --- Greenhouse's single-job feed -------------------------------------------

def read_greenhouse(body: bytes) -> PageFacts:
    try:
        data = json.loads(body.decode("utf-8-sig", errors="replace"))
    except (ValueError, RecursionError):
        return PageFacts()
    if not isinstance(data, dict):
        return PageFacts()
    place = data.get("location")
    name = clean(place.get("name"), 5000) if isinstance(place, dict) else ""
    pay = []
    ranges = data.get("pay_input_ranges")
    for item in ranges if isinstance(ranges, list) else []:
        if isinstance(item, dict):
            low, high = item.get("min_cents"), item.get("max_cents")
            pay.append(_money(low / 100 if isinstance(low, (int, float)) else None,
                              high / 100 if isinstance(high, (int, float)) else None,
                              str(item.get("currency_type") or ""), ""))
    pay = [p for p in dict.fromkeys(pay) if p]
    # "content" is HTML that has been escaped once more, so it is parsed twice.
    content = parse_html(parse_html(str(data.get("content") or "")).text()).text()
    return PageFacts(locations=[name] if name else [],
                     pay="; ".join(pay[:3]) or find_pay(content),
                     posted=clean(data.get("first_published")),
                     title=clean(data.get("title")))


# --- web pages --------------------------------------------------------------

def read_page(body: bytes) -> PageFacts:
    root = parse_html(body.decode("utf-8-sig", errors="replace"))
    facts = PageFacts()
    for script in root.nodes("script"):
        if "ld+json" in script.attrs.get("type", "").lower():
            for posting in _postings("".join(c for c in script.children if isinstance(c, str))):
                _from_posting(posting, facts)
    _from_microdata(root, facts)
    for heading in root.nodes(cls="banner__text__title"):     # Avature: the address can hold an internal name
        facts.title = facts.title or clean(heading.text())
    lines = root.lines()
    _from_labels(lines, facts)
    if not facts.pay:
        facts.pay = find_pay(" ".join(lines))
    return facts


def _postings(text: str):
    try:
        stack = [json.loads(text, strict=False)]
    except (ValueError, RecursionError):
        return
    while stack:
        item = stack.pop()
        if isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, dict):
            kind = item.get("@type")
            if "JobPosting" in (kind if isinstance(kind, list) else [kind]):
                yield item
            elif "@graph" in item:
                stack.append(item["@graph"])


def _items(value) -> list:
    return value if isinstance(value, list) else [] if value is None else [value]


def _named(value) -> str:
    if isinstance(value, dict):
        value = value.get("name")
    return clean(value) if isinstance(value, str) else ""


def _from_posting(posting: dict, facts: PageFacts) -> None:
    for place in _items(posting.get("jobLocation")):
        address = place.get("address") if isinstance(place, dict) else None
        if isinstance(address, dict):
            parts = [_named(address.get(k)) for k in
                     ("addressLocality", "addressRegion", "addressCountry")]
            text = ", ".join(p for p in parts if p)
        else:
            text = _named(address) or _named(place)
        if text and text not in facts.locations:
            facts.locations.append(text)
    if any("telecommute" in str(kind).lower() for kind in _items(posting.get("jobLocationType"))):
        facts.remote = True
        for area in _items(posting.get("applicantLocationRequirements")):
            if _named(area):
                facts.locations.append(f"Remote, {_named(area)}")
    salary = posting.get("baseSalary")
    if isinstance(salary, dict) and not facts.pay:
        value = salary.get("value")
        value = value if isinstance(value, dict) else {"value": value}
        facts.pay = _money(value.get("minValue") or value.get("value"), value.get("maxValue"),
                           str(salary.get("currency") or ""), str(value.get("unitText") or ""))
    facts.posted = facts.posted or clean(posting.get("datePosted"), 40)
    facts.title = facts.title or _named(posting.get("title"))


_ADDRESS = ("addressLocality", "addressRegion", "addressCountry")
# Some pages put the whole place in streetAddress: "Example Town, IL, 62701". A real street
# doesn't count, because without a state or country it would look like a place elsewhere.
_WHOLE_PLACE = re.compile(r"[^\d,][^,]*(?:,[^,]+)*,\s*[A-Z]{2}(?:,\s*[\dA-Z][\dA-Z -]{2,9})?")


def _from_microdata(root, facts: PageFacts) -> None:
    """Fields marked itemprop="...", as on some SuccessFactors pages."""
    def value(node) -> str:
        return clean(node.attrs.get("content") or node.text())

    places = []
    for node in root.nodes():
        name = node.attrs.get("itemprop", "")
        if name == "jobLocation":
            found = {}
            for inner in node.nodes():
                if inner.attrs.get("itemprop") in (*_ADDRESS, "streetAddress"):
                    found.setdefault(inner.attrs["itemprop"], value(inner))
            text = ", ".join(found[k] for k in _ADDRESS if found.get(k))
            if not text and _WHOLE_PLACE.fullmatch(found.get("streetAddress", "")):
                text = found["streetAddress"]
            if text and text not in places:
                places.append(text)
        elif name == "jobLocationType" and "telecommute" in value(node).lower():
            facts.remote = True
        elif name == "datePosted":
            facts.posted = facts.posted or clean(value(node), 40)
        elif name == "title":
            facts.title = facts.title or value(node)
    facts.locations = facts.locations or places


# --- a place from the address, when the page gives none ---------------------

# Left over in front of a title, these are part of a job's name, not a place. A wrong word here
# sends one extra role; a missing one can hide a role, so the list is generous.
_NOT_A_PLACE = {"senior", "sr", "junior", "jr", "lead", "principal", "staff", "associate", "assistant",
                "deputy", "vice", "executive", "global", "regional", "field", "multi", "multiple",
                "various", "virtual", "anywhere", "flexible", "based",
                "head", "chief", "group", "interim", "acting", "technical", "digital", "business",
                "corporate", "commercial", "strategic", "national", "nationwide", "international",
                "telework", "telecommute", "home", "work"}


def place_from_address(run_together: str, title: str) -> str:
    """SuccessFactors addresses run city, title, and postcode together, and some pages name no
    location. 'Rivertown Garden Planner ParksPaths' less the page's own title,
    'Garden Planner - Parks/Paths', leaves 'Rivertown'. '' when that isn't clear-cut."""
    def squeezed(text: str) -> str:
        return "".join(words(text).split())

    pieces, wanted = run_together.split(), squeezed(title)
    for start in range(1, len(pieces) if wanted else 0):
        for end in range(start + 1, len(pieces) + 1):
            if squeezed(" ".join(pieces[start:end])) == wanted:
                if _NOT_A_PLACE & set(words(" ".join(pieces[:start])).split()):
                    return ""
                return ", ".join(p for p in (" ".join(pieces[:start]), " ".join(pieces[end:])) if p)
    return ""


# Written as "Label: value" on one line, as on other SuccessFactors pages.
_PLACE_LABELS = {"location", "locations", "job location", "job locations", "job location short",
                 "posting location", "posting locations", "primary location", "work location"}
_NOT_A_VALUE = {"all", "any", "select", "select one", "clear", "none",      # search box choices
                "na", "n a", "not applicable"}
_LABELS = {"country": "country", "country region": "country", "state": "state",
           "state province": "state", "city": "city"}


def _from_labels(lines: list[str], facts: PageFacts) -> None:
    found, places, remote_in = {}, [], []
    for index, line in enumerate(lines):
        following = lines[index + 1] if index + 1 < len(lines) else ""
        head, colon, tail = line.partition(":")
        name = _LABELS.get(words(head).strip())
        if name and name not in found:
            value = tail.strip() if tail.strip() else following
            if value and words(value).strip() not in _LABELS and words(value).strip() not in _NOT_A_VALUE:
                found[name] = clean(value, 80)
        elif words(head).strip() in _PLACE_LABELS and tail.strip():
            places.append(clean(tail))
        elif words(head).strip() == "workplace type":
            facts.remote = facts.remote or words(tail).strip() in ("remote", "fully remote")
        elif words(head).strip() == "date published":
            facts.posted = facts.posted or clean(tail.strip() or following, 40)
        elif words(head).strip() == "job name":
            facts.title = facts.title or clean(tail.strip() or following)
        remote = re.search(r"\bcan be based remotely\b[\s:]*(.*)", clean(line), re.I)
        if remote:                        # "This role can be based remotely in United States"
            rest = remote.group(1).strip(" .")
            country = re.match(r"(?:in|from|within)\s+(?:the\s+)?(\w.*)", rest, re.I)
            if country:
                facts.remote = True
                remote_in = [f"Remote, {clean(country.group(1), 80)}"]
            else:
                answer = words(rest or following).split()
                facts.remote = facts.remote or bool(answer) and answer[0] == "yes"
    if not facts.locations and found:
        text = ", ".join(found[k] for k in ("city", "state", "country") if k in found)
        facts.locations = [text]
    facts.locations = remote_in + (facts.locations or places)
