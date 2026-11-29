import re
from unicodedata import normalize

from app.themes.query_genre_terms import CONTEXT_TERMS, QUERY_GENRE_TERMS

_ALIASES = {term: genre for genre, terms in QUERY_GENRE_TERMS.items() for term in terms}
_TERMS = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, sorted(_ALIASES, key=len, reverse=True))) + r")(?!\w)")
_CLAUSE = re.compile(r"[.;!?]|\b(?:but|however|preferably|ideally|instead(?! of\b))\b")
_NEGATION = re.compile(
    r"\b(?:no|not(?! only\b)|non|without|avoid(?:ing)?|except|exclud(?:e|ing)|rather than|instead of)\b"
)
_TOPIC = re.compile(r"\b(?:about|where|whose|in which|featuring|follows?)\b")
_MEDIA = re.compile(r"^\s+(?:movie|film|series|show|drama|comedy|thriller|genre)s?\b")
_PREFERENCE = re.compile(r"\b(?:something|anything|want|prefer|looking for|watch)\s+(?:an?\s+)?$")
_SPACING = str.maketrans({"-": " ", "‐": " ", "‑": " ", "–": " ", "—": ",", "’": "'"})


def detect_explicit_genre(query: str) -> str | None:
    """Return a single unambiguous positive genre mention from a short query."""
    text = " ".join(normalize("NFKC", query).casefold().translate(_SPACING).split())
    text = re.sub(r"\banything but\b", "except", text)
    text = re.sub(r"\b(?:don't|doesn't|isn't|aren't|wouldn't)\b", "not", text)
    found: set[str] = set()
    for clause in _CLAUSE.split(text):
        for match in _TERMS.finditer(clause):
            term = match.group()
            before, after = clause[:match.start()], clause[match.end():]
            if _NEGATION.search(before) or _TOPIC.search(before):
                continue
            if (term in CONTEXT_TERMS and clause.strip(" ,:") != term
                    and not (_MEDIA.match(after) or _PREFERENCE.search(before))):
                continue
            found.add(_ALIASES[term])
            if len(found) > 1:
                return None
    return next(iter(found), None)
