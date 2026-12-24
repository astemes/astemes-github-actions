"""Version comparison for VI packages and NI software: dotted numbers, missing parts count as 0."""
import re

_NUMERIC = re.compile(r"\d+(?:\.\d+)*")


def parse(text):
    """The leading numbers of a version as a tuple, or None ("2023 Q4" is not a dotted version)."""
    text = (text or "").strip()
    match = _NUMERIC.match(text)
    if not match or text[match.end():match.end() + 1] not in ("", "-", "+", ".", "~"):
        return None
    return tuple(int(part) for part in match.group().split("."))


def key(text):
    """A sort key that treats 1.0 and 1.0.0 as equal. Unreadable versions sort first."""
    parts = list(parse(text) or (-1,))
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def at_most(version, bound):
    """True if version <= bound, reading 23.3.4.49152 as part of 23.3.4."""
    parts, limit = parse(version), parse(bound)
    width = len(limit)
    return (parts + (0,) * width)[:width] <= limit
