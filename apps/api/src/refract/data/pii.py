"""Deterministic personal-data detection. Flags columns that look like emails, phones, names, addresses, ids and
card numbers, from the column name and from a small sample of values. Flagged columns never have example values
sent to a model unless the owner switches that on per column."""
import re
from collections.abc import Iterable
from typing import Any, Literal

PiiKind = Literal["email", "phone", "name", "address", "national_id", "birth_date", "ip_address", "card"]

_NAME_HINTS: list[tuple[PiiKind, re.Pattern[str]]] = [
    ("email", re.compile(r"e[-_ ]?mail")),
    ("phone", re.compile(r"(^|[_\W])(phone|mobile|cell|telephone|tel|fax)([_\W]|$)")),
    ("name", re.compile(r"((first|last|full|middle|sur|given|maiden|contact|customer|employee|patient|person|user"
                        r"|client)[_ ]?name)|^name$|^fullname$|^person$")),
    ("address", re.compile(r"address|street|postal|post[_ ]?code|zip[_ ]?code|^zip$")),
    ("national_id", re.compile(r"ssn|social[_ ]?sec|national[_ ]?id|passport|tax[_ ]?id|aadhaar|aadhar|nino|driver"
                               r"[_ ]?licen")),
    ("birth_date", re.compile(r"birth|(^|[_\W])dob([_\W]|$)")),
    ("ip_address", re.compile(r"(^|[_\W])ip([_ ]?addr(ess)?)?([_\W]|$)")),
    ("card", re.compile(r"card[_ ]?(number|no|num)|credit[_ ]?card|(^|[_\W])iban([_\W]|$)|(^|[_\W])pan([_\W]|$)")),
]
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
_IPV4 = re.compile(r"^(?:\d{1,3}\.){3}\d{1,3}$")
_PHONE = re.compile(r"^\+?\d[\d\s().\-]{6,18}\d$")
_SSN = re.compile(r"^\d{3}-\d{2}-\d{4}$")
_DATEISH = re.compile(r"^\d{4}-\d{2}-\d{2}")
THRESHOLD = 0.6  # share of sampled values that must match a value pattern


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
        alt = not alt
    return total % 10 == 0


def _is_card(v: str) -> bool:
    digits = re.sub(r"[ -]", "", v)
    return digits.isdigit() and 13 <= len(digits) <= 19 and _luhn(digits)


def _is_phone(v: str) -> bool:
    digits = re.sub(r"\D", "", v)
    # needs a separator or a leading +, so plain numeric ids and amounts are not mistaken for phone numbers
    return bool(_PHONE.match(v)) and 7 <= len(digits) <= 15 and (v.startswith("+") or bool(re.search(r"[\s().\-]", v))) \
        and not _DATEISH.match(v)


_VALUE_TESTS: list[tuple[PiiKind, Any]] = [
    ("email", lambda v: bool(_EMAIL.match(v))),
    ("ip_address", lambda v: bool(_IPV4.match(v)) and all(int(p) <= 255 for p in v.split("."))),
    ("national_id", lambda v: bool(_SSN.match(v))),
    ("card", _is_card),
    ("phone", _is_phone),
]


def by_name(name: str) -> PiiKind | None:
    n = name.lower().strip()
    for kind, rx in _NAME_HINTS:
        if rx.search(n):
            return kind
    return None


def by_values(values: Iterable[Any]) -> PiiKind | None:
    vals = [str(v).strip() for v in values if v is not None and str(v).strip()]
    if len(vals) < 3:
        return None
    for kind, test in _VALUE_TESTS:
        hits = sum(1 for v in vals if test(v))
        if hits / len(vals) >= THRESHOLD:
            return kind
    return None


def classify(name: str, values: Iterable[Any] = ()) -> PiiKind | None:
    """The column's personal-data kind, or None. A value pattern outranks a name hint (an `id` full of emails is email)."""
    return by_values(values) or by_name(name)


def hidden_columns(columns: Iterable[Any], privacy: dict[str, bool]) -> set[str]:
    """Columns whose example values must not leave the server: flagged and not opted in, or explicitly hidden.
    `privacy` maps column -> share_examples (True = the owner allows sending examples)."""
    out: set[str] = set()
    for c in columns:
        choice = privacy.get(c.name)
        if choice is False or (c.pii and choice is not True):
            out.add(c.name)
    return out
