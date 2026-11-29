"""Shared normalization for stored title keys and search input."""
from unicodedata import category, normalize

APOSTROPHES = "'’ʼ‘"


def title_key(title: str | None) -> str | None:
    if not title:
        return None
    folded = normalize("NFKC", title).casefold()
    # Keep letters, digits, accents and meaningful symbols. Punctuation marks are
    # word boundaries except apostrophes, which may be omitted within a word.
    words = "".join(
        " " if category(char).startswith("P") else char
        for char in folded if char not in APOSTROPHES
    )
    return " ".join(normalize("NFKC", words).split()) or None
