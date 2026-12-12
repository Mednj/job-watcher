"""Wording-tolerant title matching with three tiers.

* strong   - every search term (or an equivalent) is in the title: normal alert.
* possible - every subject term matches but the job type differs (e.g. "Architecte
             Cloud" for "Ingénieur Cloud"), or most of a long query matches:
             alerted, marked "Possible match".
* near     - some subject term matches: kept in the dashboard as a near miss,
             never alerted.

Matching is pure string work on short titles (microseconds), so it adds no
latency. Equivalent terms live in app/synonyms.json; each search can add
its own terms ("Also match").
"""

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

BANK_PATH = Path(__file__).parent / "synonyms.json"
STOPWORDS = {
    "a", "and", "au", "aux", "d", "de", "des", "du", "en", "et", "for", "in", "l", "la",
    "le", "les", "of", "on", "or", "ou", "pour", "the", "to", "un", "une", "with",
    "h", "f", "m", "x", "hf", "fh",
}
# Gender markers such as "(H/F)", "H/F", "F/H/X", "M/F" carry no meaning for matching.
GENDER = re.compile(r"\(?\b[hfmx](?:\s*/\s*[hfmx]){1,2}\b\)?")
FEMININE = (
    ("trice", "teur"),
    ("euse", "eur"),
    ("ienne", "ien"),
    ("enne", "en"),
    ("iere", "ier"),
    ("eure", "eur"),
    ("ante", "ant"),
    ("ente", "ent"),
)
PLURAL_SAFE = {"devops", "aws", "ops", "secops", "k8s", "ios", "sas", "saas", "paas", "iaas"}


def fold(value: str) -> str:
    value = "".join(
        c for c in unicodedata.normalize("NFKD", value) if not unicodedata.combining(c)
    ).casefold()
    return GENDER.sub(" ", value)


def canon(token: str) -> str:
    """One canonical form for plural, feminine and masculine variants of a word."""
    if token in PLURAL_SAFE or len(token) <= 3:
        return token
    if token.endswith(("s", "x")) and not token.endswith(("ss", "us", "is")):
        token = token[:-1]
    for ending, replacement in FEMININE:
        if token.endswith(ending) and len(token) > len(ending) + 2:
            return token[: -len(ending)] + replacement
    return token


def tokens(value: str) -> list[str]:
    return [canon(t) for t in re.findall(r"[a-z0-9+#]+", fold(value)) if t not in STOPWORDS]


def phrase(value: str) -> tuple[str, ...]:
    return tuple(tokens(value))


@lru_cache(maxsize=1)
def bank():
    data = json.loads(BANK_PATH.read_text(encoding="utf-8"))
    groups, roles = {}, set()
    for kind in ("roles", "terms"):
        for group in data.get(kind, []):
            members = {phrase(item) for item in group if phrase(item)}
            for member in members:
                groups.setdefault(member, set()).update(members)
                if kind == "roles" and len(member) == 1:
                    roles.add(member[0])
    return groups, roles


def contains(title: tuple[str, ...], words: tuple[str, ...]) -> bool:
    size = len(words)
    return any(title[i : i + size] == words for i in range(len(title) - size + 1))


def equivalents(words: tuple[str, ...]) -> set[tuple[str, ...]]:
    return bank()[0].get(words, set()) | {words}


def query_terms(keywords: str) -> list[tuple[str, ...]]:
    """Split a query into terms, keeping known multi-word terms ("chef de projet") whole."""
    words = tokens(keywords)
    groups = bank()[0]
    terms, i = [], 0
    while i < len(words):
        for size in (3, 2):
            candidate = tuple(words[i : i + size])
            if len(candidate) == size and candidate in groups:
                terms.append(candidate)
                i += size
                break
        else:
            terms.append((words[i],))
            i += 1
    return terms


def score(title: str, keywords: str, extra_terms=()) -> tuple[str | None, float]:
    """Return (tier, score) for a title against a search's keywords and own terms."""
    words = tuple(tokens(title))
    if not words:
        return None, 0.0
    for extra in extra_terms:
        target = phrase(extra)
        if target and any(contains(words, form) for form in equivalents(target)):
            return "strong", 1.0
    terms = query_terms(keywords)
    if not terms:
        return None, 0.0
    roles = bank()[1]
    matched = [any(contains(words, form) for form in equivalents(term)) for term in terms]
    if all(matched):
        return "strong", 1.0
    subject = [m for term, m in zip(terms, matched) if not (len(term) == 1 and term[0] in roles)]
    value = sum(matched) / len(terms)
    if subject and all(subject):
        return "possible", value
    if len(subject) >= 3 and sum(subject) / len(subject) >= 2 / 3:
        return "possible", value
    if any(subject):
        return "near", value
    # Partial overlap: a subject word inside a longer title word ("cloud" in "multicloud").
    stems = [term[0] for term in terms if len(term) == 1 and len(term[0]) >= 4]
    if any(stem in word and stem != word for stem in stems for word in words):
        return "near", 0.25
    return None, 0.0


def suggestions(title: str, keywords: str, extra_terms=()) -> list[str]:
    """Title words that a search does not cover yet, offered as new terms."""
    covered = set()
    for term in query_terms(keywords) + [phrase(x) for x in extra_terms]:
        for form in equivalents(term):
            covered.update(form)
    result = []
    for word in re.findall(r"[a-z0-9+#]+", fold(title)):
        if word in STOPWORDS or len(word) < 2 or canon(word) in covered or word in result:
            continue
        result.append(word)
    return result[:8]
