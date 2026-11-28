"""Resolve duplicate source records without merging ambiguous TMDB/IMDb identities."""

from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from itertools import combinations
from unicodedata import normalize


class SourceIdentityAudit:
    """Record every distinct conflicting ID link, including rows rejected by quality filters."""

    def __init__(self) -> None:
        self.tmdb_first: dict[int, tuple[str, int]] = {}
        self.imdb_first: dict[str, tuple[int, int]] = {}
        self.tmdb_multiple: dict[int, dict[str, int]] = {}
        self.imdb_multiple: dict[str, dict[int, int]] = {}

    def observe(self, tmdb: int | None, imdb: str | None, source_row: int) -> None:
        if tmdb is None or imdb is None:
            return
        first_imdb, first_tmdb_row = self.tmdb_first.setdefault(tmdb, (imdb, source_row))
        if first_imdb != imdb:
            self.tmdb_multiple.setdefault(tmdb, {first_imdb: first_tmdb_row}).setdefault(imdb, source_row)
        first_tmdb, first_imdb_row = self.imdb_first.setdefault(imdb, (tmdb, source_row))
        if first_tmdb != tmdb:
            self.imdb_multiple.setdefault(imdb, {first_tmdb: first_imdb_row}).setdefault(tmdb, source_row)

    def records(self) -> Iterator[dict]:
        for tmdb, links in self.tmdb_multiple.items():
            yield {"scope": "source", "reason": "tmdb_has_multiple_imdb_ids", "tmdb_id": tmdb,
                   "links": [{"imdb_id": imdb, "source_row": row} for imdb, row in links.items()]}
        for imdb, links in self.imdb_multiple.items():
            yield {"scope": "source", "reason": "imdb_has_multiple_tmdb_ids", "imdb_id": imdb,
                   "links": [{"tmdb_id": tmdb, "source_row": row} for tmdb, row in links.items()]}


@dataclass(slots=True)
class Candidate:
    movie: dict
    fingerprint: bytes
    corrections: dict
    image_exclusion: str | None = None
    quality: tuple[int, ...] = field(init=False)

    def __post_init__(self) -> None:
        self.refresh_quality()

    def refresh_quality(self) -> None:
        movie = self.movie
        optional = (
            "original_title", "release_date", "runtime", "backdrop_url", "directors", "writers", "keywords",
            "tagline", "homepage", "production_companies", "production_countries", "spoken_languages",
            "original_language", "imdb_id", "imdb_rating", "imdb_vote_count", "budget", "revenue",
        )
        self.quality = (
            sum(bool(movie[field]) for field in optional),
            len(set(movie["overview"].casefold().split())), len(movie["overview"]), len(movie["cast"]),
            int(bool(movie["backdrop_url"])), movie["tmdb_vote_count"], -movie["source_row"],
        )


def title_keys(movie: dict) -> set[str]:
    return {key for field in ("title", "original_title") if movie[field]
            and (key := "".join(c for c in normalize("NFKC", movie[field]).casefold() if c.isalnum()))}


def same_imdb_movie(first: dict, second: dict) -> bool:
    if not title_keys(first).intersection(title_keys(second)):
        return False
    if first["release_year"] and second["release_year"] and first["release_year"] != second["release_year"]:
        return False
    return first["overview"].casefold() == second["overview"].casefold() or any(
        {name.casefold() for name in first[field]}.intersection(name.casefold() for name in second[field])
        for field in ("cast", "directors")
    )


def identity_record(candidate: Candidate) -> dict:
    return {key: candidate.movie[key] for key in ("source_row", "tmdb_id", "imdb_id", "title", "release_year")}


def deduplicate(candidates: Iterable[Candidate], *, audit: bool = False) -> tuple[list[Candidate], list, list]:
    """Keep one eligible record per TMDB ID, then resolve corroborated IMDb matches."""
    by_tmdb: dict[int, list[Candidate]] = defaultdict(list)
    for candidate in candidates:
        by_tmdb[candidate.movie["tmdb_id"]].append(candidate)

    discarded: list[tuple[Candidate, str, int]] = []
    conflicts: list[dict] = []
    blocked_imdb: set[str] = set()
    winners: dict[int, Candidate] = {}
    by_imdb: dict[str, list[Candidate]] = defaultdict(list)
    for tmdb, group in by_tmdb.items():
        best, *others = sorted(group, key=lambda candidate: candidate.quality, reverse=True)
        winners[tmdb] = best
        ids = {candidate.movie["imdb_id"] for candidate in group if candidate.movie["imdb_id"]}
        if len(ids) > 1:
            blocked_imdb.update(ids)
            if audit:
                conflicts.append({"scope": "eligible", "reason": "tmdb_has_multiple_imdb_ids", "tmdb_id": tmdb,
                                  "selected_source_row": best.movie["source_row"],
                                  "records": [identity_record(record) for record in group]})
        if best.movie["imdb_id"]:
            by_imdb[best.movie["imdb_id"]].append(best)
        if audit:
            seen = {best.fingerprint}
            for candidate in others:
                reason = "duplicate_exact" if candidate.fingerprint in seen else "duplicate_tmdb"
                discarded.append((candidate, reason, best.movie["source_row"]))
                seen.add(candidate.fingerprint)

    for imdb, group in by_imdb.items():
        if len(group) < 2:
            continue
        if imdb in blocked_imdb or not all(same_imdb_movie(a.movie, b.movie) for a, b in combinations(group, 2)):
            if audit:
                conflicts.append({"scope": "eligible", "reason": "imdb_shared_by_ambiguous_tmdb_ids", "imdb_id": imdb,
                                  "records": [identity_record(record) for record in group]})
            continue
        best, *others = sorted(group, key=lambda candidate: candidate.quality, reverse=True)
        for candidate in others:
            del winners[candidate.movie["tmdb_id"]]
            if audit:
                discarded.append((candidate, "duplicate_imdb", best.movie["source_row"]))

    return list(winners.values()), discarded, conflicts
