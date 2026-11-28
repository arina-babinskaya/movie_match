from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, joinedload

from app.config import CATALOG_PREFIXES, CatalogMode
from app.contracts import Genre, HistoryEntry, Movie, SearchRequest
from app.db.models import AnonymousSession, Favorite, GenreRow, History, MovieGenre, MovieRow

SESSION_LIFETIME = timedelta(days=30)


def movie_contract(row: MovieRow) -> Movie:
    return Movie(
        id=row.id, external_id=row.external_id, title=row.title,
        original_title=row.original_title, overview=row.overview,
        genres=[genre.slug for genre in row.genres], release_year=row.release_year,
        rating=row.rating, poster_url=row.poster_url, original_language=row.original_language,
    )


class CatalogRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def movies(self, ids: Iterable[UUID] | None = None, *, mode: CatalogMode | None = None) -> list[Movie]:
        statement = select(MovieRow).options(joinedload(MovieRow.genres)).order_by(MovieRow.id)
        if ids is not None:
            statement = statement.where(MovieRow.id.in_(ids))
        if mode is not None:
            statement = statement.where(MovieRow.external_id.startswith(CATALOG_PREFIXES[mode]))
        return [movie_contract(row) for row in self.db.scalars(statement).unique()]

    def genres(self, mode: CatalogMode) -> list[Genre]:
        used = (select(MovieGenre.genre_slug).join(MovieRow)
                .where(MovieRow.external_id.startswith(CATALOG_PREFIXES[mode])))
        return [
            Genre(slug=row.slug, name=row.name)
            for row in self.db.scalars(select(GenreRow).where(GenreRow.slug.in_(used)).order_by(GenreRow.name, GenreRow.slug))
        ]


class VisitorRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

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

    def favorites(self, session_id: str) -> list[Movie]:
        statement = (
            select(MovieRow).join(Favorite, Favorite.movie_id == MovieRow.id)
            .where(Favorite.session_id == session_id).options(joinedload(MovieRow.genres))
            .order_by(Favorite.created_at.desc(), Favorite.movie_id)
        )
        return [movie_contract(row) for row in self.db.scalars(statement).unique()]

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
