"""Which roles count: title groups, then location."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .places import STATES, Place, longest_first
from .readers import Job
from .text import clean, first_phrase, has_phrase, tokens, words

TITLE_MATCH, GLANCE = 1, 2
PASS, FAIL, UNKNOWN = "pass", "fail", "unknown"
FIRST_PLACE = "first place"               # why a location is unknown: the list may leave some out

_US_NAMES = ("us", "usa", "u s", "u s a", "united states", "united states of america")

# Countries, regions, and the foreign cities and provinces most often written without a
# country. Georgia is left out: in these lists it is the US state.
FOREIGN = tuple(words(n).strip() for n in """
Afghanistan|Albania|Algeria|Argentina|Armenia|Australia|Austria|Azerbaijan|Bahrain|Bangladesh|
Belarus|Belgium|Bolivia|Bosnia|Botswana|Brazil|Brasil|Bulgaria|Cambodia|Cameroon|Canada|Chile|
China|Colombia|Costa Rica|Croatia|Cuba|Cyprus|Czechia|Czech Republic|Denmark|Dominican Republic|
Ecuador|Egypt|El Salvador|England|Estonia|Ethiopia|Finland|France|Germany|Deutschland|Ghana|
Greece|Guatemala|Honduras|Hong Kong|Hungary|Iceland|India|Indonesia|Iraq|Ireland|Israel|Italy|
Ivory Coast|Jamaica|Japan|Jordan|Kazakhstan|Kenya|Korea|South Korea|Kuwait|Latvia|Lebanon|
Lithuania|Luxembourg|Macau|Malaysia|Malta|Mauritius|Mexico|Moldova|Mongolia|Morocco|Mozambique|
Namibia|Nepal|Netherlands|New Zealand|Nicaragua|Nigeria|Norway|Oman|Pakistan|Panama|Paraguay|
Peru|Philippines|Poland|Portugal|Qatar|Romania|Russia|Rwanda|Saudi Arabia|Scotland|Senegal|
Serbia|Singapore|Slovakia|Slovenia|South Africa|Spain|Sri Lanka|Sweden|Switzerland|Taiwan|
Tanzania|Thailand|Tunisia|Turkey|Turkiye|Uganda|Ukraine|United Arab Emirates|UAE|
United Kingdom|UK|Great Britain|Uruguay|Uzbekistan|Venezuela|Vietnam|Viet Nam|Zambia|Zimbabwe|
Europe|European Union|EU|EMEA|APAC|LATAM|Latin America|Asia|Asia Pacific|Middle East|Africa|
Ontario|Quebec|British Columbia|Alberta|Manitoba|Saskatchewan|Nova Scotia|New Brunswick|
Toronto|Montreal|Vancouver|Calgary|Ottawa|London|Dublin|Paris|Berlin|Munich|Hamburg|Madrid|
Barcelona|Lisbon|Amsterdam|Brussels|Zurich|Stockholm|Copenhagen|Oslo|Helsinki|Warsaw|Krakow|
Prague|Budapest|Bucharest|Athens|Istanbul|Tel Aviv|Dubai|Bangalore|Bengaluru|Hyderabad|Pune|
Mumbai|Chennai|New Delhi|Gurgaon|Gurugram|Noida|Tokyo|Seoul|Shanghai|Beijing|Shenzhen|Taipei|
Manila|Jakarta|Kuala Lumpur|Bangkok|Sydney|Melbourne|Auckland|Sao Paulo|Buenos Aires|Bogota|
Mexico City|Guadalajara|Monterrey
""".replace("\n", "").split("|"))
_NO_PLACE = tuple(words(n) for n in (
    "", "multiple locations", "various", "various locations", "multiple", "tbd", "n a",
    "not specified", "hybrid", "onsite", "on site", "flexible", "location"))


@dataclass(frozen=True)
class Rules:
    include: tuple[str, ...]
    exclude: tuple[str, ...]
    glance: tuple[str, ...]
    places: tuple[Place, ...]


@dataclass(frozen=True)
class Location:
    status: str                  # PASS, FAIL, or UNKNOWN (read the job page)
    show: str = ""               # the location line in the notice
    why: str = ""


def title_group(title: str, rules: Rules, *, groups: int = 2) -> int:
    """1 = Title match, 2 = Worth a glance, 0 = doesn't count."""
    padded = words(title)
    if first_phrase(padded, rules.exclude):
        return 0
    if first_phrase(padded, rules.include):
        return TITLE_MATCH
    if groups >= 2 and first_phrase(padded, rules.glance):
        return GLANCE
    return 0


# --- location ---------------------------------------------------------------

def _your_town(text: str, places) -> Place | None:
    padded = words(text)
    for place in longest_first(places):
        if place.named_in(padded):
            return place
    # Some lists put the state first: "IL Springfield 100 Main St". Only at the start of
    # an office, so "Peoria, IL, Springfield, MO" doesn't count. The country may come before
    # the state: "US-IL-Springfield".
    for part in re.split(r"[;|/]", text):
        padded = words(part)
        for name in sorted(_US_NAMES, key=len, reverse=True):
            if padded.startswith(f" {name} "):
                padded = padded[len(name) + 1:]
                break
        for place in longest_first(places):
            if place.starts(padded):
                return place
    return None


def _is_us_only(text: str) -> bool:
    return words(text).strip() in _US_NAMES


def _names_us(text: str) -> bool:
    padded = words(text)
    return any(f" {n} " in padded for n in _US_NAMES) \
        or any(has_phrase(padded, n) for n in STATES.values())


def _has_state_code(text: str) -> bool:
    return any(code in STATES for code in re.findall(r"\b[A-Z]{2}\b", text))


def _names_foreign(text: str) -> bool:
    """A foreign place, unless it's a US town ("Lebanon, PA"), New Mexico, or New England."""
    original = tokens(text)
    lowered = [t.casefold() for t in original]
    for name in FOREIGN:
        parts = name.split()
        for start in range(len(lowered) - len(parts) + 1):
            if lowered[start:start + len(parts)] != parts:
                continue
            after = [t for t in original[start + len(parts):] if t not in ("City", "Beach")]
            us_town = bool(after) and after[0] in STATES
            new_us = parts[0] in ("mexico", "england") and lowered[start - 1:start] == ["new"]
            if not us_town and not new_us:
                return True
    return False


def _names_us_place(text: str) -> bool:
    """Any office in the text that is plainly in the US, by name or by state code."""
    return any(_names_us(part) or (_has_state_code(part) and not _names_foreign(part))
               for part in re.split(r"[;|/]", text))


def _remote_part(title: str) -> str:
    """'Manager (Remote - Mexico Only)' -> 'Remote - Mexico Only'."""
    for inside in re.findall(r"[(\[]([^)\]]*)[)\]]", title):
        if has_phrase(words(inside), "remote"):
            return inside
    match = re.search(r"\bremote\b.*", title, re.I)
    return match.group(0) if match else ""


def locate(title: str, locations: list[str], *, places, remote: str = "", country: str = "",
           city_only: bool = False) -> Location:
    stated = [text for text in locations if words(text) not in _NO_PLACE]
    shown = clean("; ".join(stated), 160)

    if not city_only:
        for text in stated:
            place = _your_town(text, places)
            if place:
                more = len(stated) > 1 or len(words(text).split()) > len(words(place.city).split()) + 5
                note = " (one of several offices)" if more else ""
                return Location(PASS, f"{place.label}{note}", "your town")

    field_remote = words(remote).strip() in ("remote", "fully remote", "true", "yes")
    text_remote = any(has_phrase(words(text), "remote") for text in stated)
    title_remote = has_phrase(words(title), "remote")
    if field_remote or text_remote or title_remote:
        evidence = stated + ([country] if country else []) \
            + ([_remote_part(title)] if title_remote else [])
        names_us = any(_names_us_place(text) for text in evidence)
        foreign = any(_names_foreign(text) for text in evidence)
        if country and not _names_us(country):
            foreign = True
        if foreign and not names_us:
            return Location(FAIL, shown, "another country")
        if text_remote:
            return Location(PASS, shown, "remote")
        how = "marked remote" if field_remote else "remote in the title"
        return Location(PASS, f"{shown} ({how})" if shown else how.capitalize(), "remote")

    if any(_is_us_only(text) for text in stated):
        return Location(PASS, "United States (remote not stated)", "us")

    if not stated:
        return Location(UNKNOWN, "", "no location")
    # Your town with no state, as "Springfield" or "Springfield, US", is a question for the job page.
    if any((words(text) if city_only else _less_country_and_zip(text)) == words(place.city)
           for text in stated for place in places):
        return Location(UNKNOWN, shown, "no state")
    return Location(FAIL, shown, "elsewhere")


def locate_job(job: Job, rules: Rules) -> Location:
    return locate(job.title, job.locations, places=rules.places, remote=job.remote,
                  country=job.country, city_only=job.city_only)


def _less_country_and_zip(text: str) -> str:
    """'Springfield, US, 62701' names the city but not the state, the same as 'Springfield'."""
    kept = re.sub(r" \d{5}(?: \d{4})? $", " ", words(text))
    for name in sorted(_US_NAMES, key=len, reverse=True):
        if kept.endswith(f" {name} "):    # whole words only, so Columbus stays Columbus
            return kept[:-len(name) - 1]
    return kept


def locate_after_page(job: Job, first: Location, facts, rules: Rules) -> Location:
    """Settle an UNKNOWN location with the job page. facts is None if it couldn't be read."""
    if facts is not None and (facts.locations or facts.remote):
        # A page that names the city without a state doesn't answer the question.
        vague = first.why == "no state" and not facts.remote and all(
            not _names_us(t) and not _has_state_code(t) and not _names_foreign(t)
            for t in facts.locations)
        if not vague:
            again = locate(job.title, facts.locations, places=rules.places,
                           remote="Remote" if facts.remote else "", country=job.country)
            bare = next((p.city for t in facts.locations for p in rules.places
                         if _less_country_and_zip(t) == words(p.city)), "")
            if again.status != PASS and bare:
                return Location(PASS, f"{bare} (state not stated)", "no state")
            if again.status != UNKNOWN:
                return again
    if first.why == "no state":
        return Location(PASS, f"{first.show} (state not stated)", "no state")
    if first.why == FIRST_PLACE:
        return Location(PASS, f"{first.show} (other places not checked)", FIRST_PLACE)
    return Location(PASS, "Location not stated", "not stated")
