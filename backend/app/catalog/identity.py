"""Identity rules shared by both catalog input formats."""

import re
from uuid import UUID, uuid5

MOVIE_NAMESPACE = UUID("97a8de8c-92cc-55ce-a4a6-ceb6d61ec02f")


def canonical_external_id(external_id: str) -> str:
    match = re.fullmatch(r"tmdb:(?:movie:)?([1-9][0-9]*)", external_id)
    if not match:
        raise ValueError(f"Invalid TMDB movie ID: {external_id}")
    return f"tmdb:{match[1]}"


def stable_movie_uuid(external_id: str) -> UUID:
    return uuid5(MOVIE_NAMESPACE, canonical_external_id(external_id))
