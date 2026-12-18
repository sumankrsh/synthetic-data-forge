"""Seeded randomness, made-up identity values, and text <-> value conversion.

All randomness goes through :class:`Rng`, which only uses ``random.Random.random()``
so the same seed gives the same files on every Python version.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import math
import random
from collections.abc import Sequence
from typing import Any

FIRST_NAMES = (
    "Ada Alma Amir Anika Bea Bram Cato Cleo Dara Eben Edda Elio Esme Fenn Gaia Hale Ines Ivo Jory Kaia "
    "Lark Lior Mara Milo Nell Noor Odo Orla Pax Pia Quin Rafe Rhea Rune Sage Seren Tamsin Teo Uma Ursa "
    "Vale Vida Wren Xan Yara Yves Zara Zeno Arlo Juno"
).split()
LAST_NAMES = (
    "Abernell Ashdown Bexley Brackwell Carrow Coldwater Dunmore Elsworth Fairbeck Fenwright Galloway Hartwell "
    "Holloway Inchmore Jessop Kestrel Larkfield Lindqvist Marchbank Merrow Northcote Oakhurst Pemberly Quarry "
    "Ravensworth Redfern Saltmarsh Sedgwick Thornbury Tillman Underhill Vance Westerby Whitlock Yardley Zellner "
    "Amberley Brightwater Cobbold Daventry Emberton Foxley Greaves Hollins Ivers Jardine Kellaway Lowther Moorcroft "
    "Nettleford"
).split()
TOWNS = (
    "Ashcombe Barrowfield Cindermoor Dunholt Eastwick Fallowmere Gorsebridge Hollowmere Ivybank Kettlesby "
    "Larkhollow Millbrook Northmere Oakenford Pebbleton Quillby Rushford Saltcombe Thistlewood Upperhay "
    "Westmere Yarrowby"
).split()
STREETS = "Mill Church Orchard Station Willow Meadow Quarry Chapel Bridge Elm Rowan Heather Kiln Ferry Granary".split()
STREET_KINDS = ("Road", "Lane", "Street", "Close", "Way", "Gardens")
COMPANY_WORDS = "Alder Beacon Copper Delta Ember Fern Granite Harbour Iris Juniper Keystone Lantern Meridian".split()
COMPANY_KINDS = ("Ltd", "Holdings", "Partners", "Group", "Services", "Logistics")
WORDS = (
    "account review update pending payment request record note follow call letter client policy cover "
    "document address change form check claim visit renewal query"
).split()
EMAIL_DOMAINS = ("example.com", "example.org", "example.net")  # reserved for documentation (RFC 2606)


class Rng:
    """A seeded random source. Each table gets its own, so adding a table changes nothing else."""

    def __init__(self, seed: int, stream: str = "") -> None:
        digest = hashlib.sha256(f"{seed}:{stream}".encode()).digest()
        self._r = random.Random(int.from_bytes(digest[:8], "big"))
        self._spare: float | None = None

    def random(self) -> float:
        return self._r.random()

    def below(self, n: int) -> int:
        """A whole number from 0 to n - 1."""
        return min(int(self._r.random() * n), n - 1)

    def between(self, lo: int, hi: int) -> int:
        return lo + self.below(hi - lo + 1)

    def uniform(self, lo: float, hi: float) -> float:
        return lo + (hi - lo) * self._r.random()

    def choice(self, seq: Sequence[Any]) -> Any:
        return seq[self.below(len(seq))]

    def weighted(self, seq: Sequence[Any], weights: Sequence[float]) -> Any:
        x = self._r.random() * sum(weights)
        acc = 0.0
        for item, w in zip(seq, weights, strict=True):
            acc += w
            if x < acc:
                return item
        return seq[-1]

    def gauss(self) -> float:
        """A standard normal draw (Box-Muller)."""
        if self._spare is not None:
            z, self._spare = self._spare, None
            return z
        u1 = 1.0 - self._r.random()
        u2 = self._r.random()
        radius = math.sqrt(-2.0 * math.log(u1))
        self._spare = radius * math.sin(2 * math.pi * u2)
        return radius * math.cos(2 * math.pi * u2)

    def sample(self, n: int, k: int) -> list[int]:
        """k distinct indices from range(n), in random order."""
        pool = list(range(n))
        k = min(k, n)
        for i in range(k):
            j = i + self.below(n - i)
            pool[i], pool[j] = pool[j], pool[i]
        return pool[:k]


def fill_format(fmt: str, rng: Rng) -> str:
    out = []
    for ch in fmt:
        if ch == "#":
            out.append(str(rng.below(10)))
        elif ch == "?":
            out.append(chr(65 + rng.below(26)))
        else:
            out.append(ch)
    return "".join(out)


def format_capacity(fmt: str) -> int:
    return 10 ** fmt.count("#") * 26 ** fmt.count("?")


def semantic_value(kind: str, rng: Rng) -> str:
    if kind == "first_name":
        return rng.choice(FIRST_NAMES)
    if kind == "last_name":
        return rng.choice(LAST_NAMES)
    if kind == "person_name":
        return f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}"
    if kind == "email":
        return f"{rng.choice(FIRST_NAMES).lower()}.{rng.choice(LAST_NAMES).lower()}@{rng.choice(EMAIL_DOMAINS)}"
    if kind == "phone":
        # Ofcom keeps 07700 900000-900999 for drama, so these numbers can't reach anyone.
        return f"07700 900{rng.below(1000):03d}"
    if kind == "postcode":
        # ZZ is not a UK postcode area.
        return f"ZZ{rng.between(1, 99)} {rng.below(10)}{chr(65 + rng.below(26))}{chr(65 + rng.below(26))}"
    if kind == "street_address":
        return f"{rng.between(1, 240)} {rng.choice(STREETS)} {rng.choice(STREET_KINDS)}, {rng.choice(TOWNS)}"
    if kind == "city":
        return rng.choice(TOWNS)
    if kind == "company":
        return f"{rng.choice(COMPANY_WORDS)} {rng.choice(COMPANY_WORDS)} {rng.choice(COMPANY_KINDS)}"
    if kind == "text":
        return " ".join(rng.choice(WORDS) for _ in range(rng.between(3, 8))).capitalize()
    raise ValueError(f"unknown semantic: {kind}")


def to_text(value: Any, ctype: str, decimals: int = 2) -> str:
    """Write a value the way it appears in the CSV."""
    if value is None:
        return ""
    if ctype == "boolean":
        return "true" if value else "false"
    if ctype == "number":
        return f"{value:.{decimals}f}"
    if ctype == "datetime":
        return value.strftime("%Y-%m-%dT%H:%M:%S")
    if ctype == "date":
        return value.isoformat()
    return str(value)


def parse(text: str, ctype: str) -> Any:
    """Read a CSV value as the contract type. Raises ValueError when it doesn't fit."""
    if text == "":
        return None
    if ctype == "integer":
        return int(text)
    if ctype == "number":
        return float(text)
    if ctype == "date":
        return dt.date.fromisoformat(text)
    if ctype == "datetime":
        return dt.datetime.fromisoformat(text).replace(tzinfo=None)
    if ctype == "boolean":
        low = text.lower()
        if low in ("true", "1", "yes"):
            return True
        if low in ("false", "0", "no"):
            return False
        raise ValueError(f"not a boolean: {text}")
    return text


def ordinal(value: Any) -> float:
    """A number for any orderable value (dates become day numbers)."""
    if isinstance(value, dt.datetime):
        return (value - dt.datetime(1970, 1, 1)).total_seconds() / 86400.0
    if isinstance(value, dt.date):
        return float(value.toordinal())
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    return float(value)
