"""US states, and the towns you list in the config."""

from __future__ import annotations

from dataclasses import dataclass

from .text import has_phrase, words

STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia",
    "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois",
    "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
    "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon",
    "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia",
    "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
    "PR": "Puerto Rico"}


@dataclass(frozen=True)
class Place:
    """One town: Place("Springfield", "IL")."""
    city: str
    code: str

    @property
    def state(self) -> str:
        return STATES[self.code]

    @property
    def label(self) -> str:
        return f"{self.city}, {self.code}"

    def named_in(self, padded: str) -> bool:
        """The town with its state after it, in text that went through words()."""
        return has_phrase(padded, f"{self.city} {self.code}") \
            or has_phrase(padded, f"{self.city} {self.state}")

    def starts(self, padded: str) -> bool:
        """The state first, as some lists write it: "IL Springfield 100 Main St"."""
        return padded.startswith((words(f"{self.code} {self.city}"), words(f"{self.state} {self.city}")))


def read_place(text: str) -> Place | None:
    """'Springfield, IL' -> Place, or None if it isn't written that way."""
    city, comma, code = text.rpartition(",")
    city, code = " ".join(city.split()), code.strip().upper()
    return Place(city, code) if comma and words(city).strip() and code in STATES else None


def longest_first(places) -> list[Place]:
    """So that "North Springfield" is tried before "Springfield"."""
    return sorted(places, key=lambda place: len(place.city), reverse=True)
