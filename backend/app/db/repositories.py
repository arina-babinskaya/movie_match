from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from typing import Any
from uuid import UUID

from sqlalchemy import any_, bindparam, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import ARRAY, aggregate_order_by, insert
from sqlalchemy.orm import Session, joinedload, undefer
from sqlalchemy.sql.elements import TextClause

from app.catalog.genres import GENRE_NAMES
from app.catalog.media import image_cache_lookup
from app.catalog.titles import title_key
from app.config import CATALOG_PREFIXES, CatalogMode
from app.contracts import CatalogMovie, Genre, HistoryEntry, Movie, MovieDetails, SearchRequest
from app.db.models import AnonymousSession, Favorite, GenreRow, History, MovieGenre, MovieRow
from app.themes.resolver import resolve_movie_theme

SESSION_LIFETIME = timedelta(days=30)
CATALOG_WRITE_LOCK = 1777431616


def adopt_legacy_ids(db: Session, incoming_ids: Sequence[str] | TextClause) -> None:
    """Update a matching legacy external ID in place if its canonical ID is free."""
    movies = MovieRow.__table__
    existing = movies.alias("canonical")
    normalized = func.replace(movies.c.external_id, "tmdb:movie:", "tmdb:")
    occupied = select(existing.c.id).where(existing.c.external_id == normalized).correlate(movies).exists()
    db.execute(update(movies).where(
        movies.c.external_id.startswith("tmdb:movie:"), normalized.in_(incoming_ids), ~occupied,
    ).values(external_id=normalized))


def movie_fields(row: MovieRow, genres: list[str]) -> dict[str, Any]:
    return {
        "id": row.id, "external_id": row.external_id, "title": row.title,
        "original_title": row.original_title, "overview": row.overview, "genres": genres,
        "release_year": row.release_year, "rating": row.rating,
        "poster_url": row.poster_url, "original_language": row.original_language,
    }


def movie_contract(row: MovieRow, genres: list[str], image_url: Callable[[str | None], str | None]) -> CatalogMovie:
    return CatalogMovie(
        **movie_fields(row, genres),
        backdrop_url=row.backdrop_url, content_type=row.content_type,
        cached_poster_url=image_url(row.poster_url),
        cached_backdrop_url=image_url(row.backdrop_url),
    )


class CatalogRepository:
    def __init__(self, db: Session, cache_dir: Path | None = None) -> None:
        self.db = db
        self.cache_dir = cache_dir

    def movies(self, ids: Iterable[UUID]) -> list[CatalogMovie]:
        slugs = func.array_agg(aggregate_order_by(MovieGenre.genre_slug, MovieGenre.genre_slug))
        statement = (
            select(MovieRow, slugs.filter(MovieGenre.genre_slug.is_not(None)))
            .outerjoin(MovieGenre, MovieGenre.movie_id == MovieRow.id)
            .where(MovieRow.id == any_(bindparam("movie_ids", type_=ARRAY(MovieRow.id.type))))
            .group_by(MovieRow.id).order_by(MovieRow.id)
        )
        rows = self.db.execute(statement, {"movie_ids": list(ids)})
        image_url = image_cache_lookup(self.cache_dir)
        return [movie_contract(row, genres or [], image_url) for row, genres in rows]

    def exact_title_ids(self, query: str, mode: CatalogMode) -> list[UUID]:
        key = title_key(query)
        if key is None:
            return []
        primary = MovieRow.title_key == key
        statement = (
            select(MovieRow.id)
            .where(MovieRow.external_id.startswith(CATALOG_PREFIXES[mode]),
                   or_(primary, MovieRow.original_title_key == key))
            .order_by(primary.desc().nulls_last(), MovieRow.details["vote_count"].as_integer().desc().nulls_last(),
                      MovieRow.rating.desc().nulls_last(), MovieRow.release_year.desc().nulls_last(), MovieRow.id)
        )
        return list(self.db.scalars(statement))

    def details(self, identifier: UUID) -> MovieDetails | None:
        statement = (select(MovieRow).where(MovieRow.id == identifier)
                     .options(joinedload(MovieRow.genres), undefer(MovieRow.details)))
        row = self.db.scalars(statement).unique().one_or_none()
        if row is None:
            return None
        data = movie_contract(row, [genre.slug for genre in row.genres], image_cache_lookup(self.cache_dir)).model_dump()
        metadata = dict(row.details or {})
        source_order = metadata.pop("genre_order", ())
        # Relationships remain authoritative if an older metadata record references a removed genre.
        genres = data["genres"]
        ordered = [genre for genre in source_order if genre in genres]
        data["genres"] = list(dict.fromkeys([*ordered, *genres]))
        data["theme"] = resolve_movie_theme(data["genres"])
        return MovieDetails(**data, details=metadata) if metadata else MovieDetails(**data)

    def index_movies(self, mode: CatalogMode) -> Iterable[Movie]:
        slugs = (
            select(MovieGenre.movie_id, func.array_agg(
                aggregate_order_by(MovieGenre.genre_slug, MovieGenre.genre_slug)
            ).label("genres"))
            .group_by(MovieGenre.movie_id)
            .subquery()
        )
        statement = (
            select(MovieRow, slugs.c.genres).outerjoin(slugs, slugs.c.movie_id == MovieRow.id)
            .where(MovieRow.external_id.startswith(CATALOG_PREFIXES[mode]))
            .order_by(MovieRow.id).execution_options(yield_per=2000)
        )
        for row, genres in self.db.execute(statement):
            yield Movie(**movie_fields(row, genres or []))

    def genres(self, mode: CatalogMode) -> list[Genre]:
        used = (select(MovieGenre.genre_slug).join(MovieRow)
                .where(MovieRow.external_id.startswith(CATALOG_PREFIXES[mode])))
        genres = (Genre(slug=row.slug, name=GENRE_NAMES.get(row.slug, row.name))
                  for row in self.db.scalars(select(GenreRow).where(GenreRow.slug.in_(used))))
        return sorted(genres, key=lambda genre: (genre.name.casefold(), genre.slug))


class VisitorRepository:
    def __init__(self, db: Session, cache_dir: Path | None = None) -> None:
        self.db = db
        self.cache_dir = cache_dir

    def identify(self, token: str | None) -> str | None:
        if token is None or len(token) != 43 or not token.isascii():
            return None
        session_id = sha256(token.encode()).hexdigest()
        session = self.db.get(AnonymousSession, session_id)
        if session is None or session.created_at + SESSION_LIFETIME <= datetime.now(UTC):
            return None
        return session_id

    def create(self) -> tuple[str, str]:
        token = token_urlsafe(32)
        session_id = sha256(token.encode()).hexdigest()
        self.db.add(AnonymousSession(id=session_id))
        self.db.flush()
        return session_id, token

    def favorites(self, session_id: str) -> list[CatalogMovie]:
        statement = (
            select(MovieRow).join(Favorite, Favorite.movie_id == MovieRow.id)
            .where(Favorite.session_id == session_id).options(joinedload(MovieRow.genres))
            .order_by(Favorite.created_at.desc(), Favorite.movie_id)
        )
        image_url = image_cache_lookup(self.cache_dir)
        return [movie_contract(row, [genre.slug for genre in row.genres], image_url)
                for row in self.db.scalars(statement).unique()]

    def add_favorite(self, session_id: str, movie_id: UUID) -> None:
        self.db.execute(
            insert(Favorite).values(session_id=session_id, movie_id=movie_id).on_conflict_do_nothing()
        )

    def remove_favorite(self, session_id: str, movie_id: UUID) -> None:
        self.db.execute(delete(Favorite).where(Favorite.session_id == session_id, Favorite.movie_id == movie_id))

    def record(self, session_id: str, request: SearchRequest, count: int) -> None:
        self.db.add(History(session_id=session_id, request=request.model_dump(mode="json"), result_count=count))

    def history(self, session_id: str) -> list[HistoryEntry]:
        statement = (
            select(History).where(History.session_id == session_id)
            .order_by(History.created_at.desc(), History.id.desc()).limit(50)
        )
        return [
            HistoryEntry(id=row.id, request=SearchRequest.model_validate(row.request),
                         result_count=row.result_count, created_at=row.created_at)
            for row in self.db.scalars(statement)
        ]

    def clear_history(self, session_id: str) -> None:
        self.db.execute(delete(History).where(History.session_id == session_id))
