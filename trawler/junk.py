"""Kill-file rules: hide or score posts by poster and subject.

Rules are plain dicts stored in the config:

    {"kind": "author" | "subject" | "subject_key",
     "pattern": "text to look for (case-insensitive substring)",
     "score": -100,          # negative hides, positive rescues
     "enabled": True}

A post's score is the sum of its matching rules; it is junk when the score is
negative. ``subject_key`` matches a normalised subject so a rule learned from
one part of a set also catches the others.
"""
import re

from .parsing import parse_subject

RULE_KINDS = ("author", "subject", "subject_key")

_REPLY_PREFIX_RE = re.compile(r"^(?:\s*(?:re|aw|fwd?)\s*(?:\[\d+\])?\s*:\s*)+", re.I)


def subject_key(subject):
    """A loose key shared by similar subjects (reply prefixes and parts removed)."""
    text = _REPLY_PREFIX_RE.sub("", subject or "")
    base = parse_subject(text)["base"]
    return base or text.strip().casefold()


def header_values(header):
    """The case-folded values a rule can match against, per kind."""
    subject = header.get("subject") or ""
    return {
        "author": (header.get("author") or "").casefold(),
        "subject": subject.casefold(),
        "subject_key": subject_key(subject),
    }


def _matches(rule, values):
    if not rule.get("enabled", True):
        return False
    kind = rule.get("kind", "")
    pattern = (rule.get("pattern") or "").strip().casefold()
    return bool(pattern) and kind in values and pattern in values[kind]


def matches(rule, header):
    """Whether one rule matches a header."""
    return _matches(rule, header_values(header))


def score_header(header, rules):
    """The summed score of the rules matching a header (0 = neutral)."""
    values = header_values(header)
    total = 0
    for rule in rules or []:
        if _matches(rule, values):
            total += int(rule.get("score", 0) or 0)
    return total


def is_junk(header, rules):
    """Whether the header should be hidden (its score is negative)."""
    return score_header(header, rules) < 0
