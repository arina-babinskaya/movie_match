from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, JSON, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class MovieGenre(Base):
    __tablename__ = "movie_genres"
    __table_args__ = (Index("ix_movie_genres_genre_slug", "genre_slug"),)

    movie_id: Mapped[UUID] = mapped_column(ForeignKey("movies.id", ondelete="CASCADE"), primary_key=True)
    genre_slug: Mapped[str] = mapped_column(ForeignKey("genres.slug", ondelete="CASCADE"), primary_key=True)


class GenreRow(Base):
    __tablename__ = "genres"

    slug: Mapped[str] = mapped_column(String(50), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))


class MovieRow(Base):
    __tablename__ = "movies"
    __table_args__ = (
        CheckConstraint("release_year BETWEEN 1870 AND 2200", name="ck_movies_year"),
        CheckConstraint("rating BETWEEN 0 AND 10", name="ck_movies_rating"),
        CheckConstraint("content_type IN ('movie', 'series')", name="ck_movies_content_type"),
        Index("ix_movies_title_key", "title_key", postgresql_using="hash"),
        Index("ix_movies_original_title_key", "original_title_key", postgresql_using="hash"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    external_id: Mapped[str] = mapped_column(String(200), unique=True)
    title: Mapped[str] = mapped_column(String(500))
    original_title: Mapped[str | None] = mapped_column(String(500))
    title_key: Mapped[str | None] = mapped_column(Text, deferred=True)
    original_title_key: Mapped[str | None] = mapped_column(Text, deferred=True)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True), deferred=True)
    overview: Mapped[str | None] = mapped_column(Text)
    release_year: Mapped[int | None]
    rating: Mapped[float | None] = mapped_column(Float)
    poster_url: Mapped[str | None] = mapped_column(String(2048))
    backdrop_url: Mapped[str | None] = mapped_column(String(2048))
    content_type: Mapped[str | None] = mapped_column(String(6))
    imdb_id: Mapped[str | None] = mapped_column(String(32))
    original_language: Mapped[str | None] = mapped_column(String(3))
    genres: Mapped[list[GenreRow]] = relationship(secondary="movie_genres", order_by="GenreRow.slug")


class AnonymousSession(Base):
    __tablename__ = "anonymous_sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Favorite(Base):
    __tablename__ = "favorites"
    __table_args__ = (
        Index("ix_favorites_movie_id", "movie_id"),
        Index("ix_favorites_session_created", "session_id", "created_at"),
    )

    session_id: Mapped[str] = mapped_column(ForeignKey("anonymous_sessions.id", ondelete="CASCADE"), primary_key=True)
    movie_id: Mapped[UUID] = mapped_column(ForeignKey("movies.id", ondelete="CASCADE"), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class History(Base):
    __tablename__ = "search_history"
    __table_args__ = (
        Index("ix_history_session_created", "session_id", "created_at"),
        CheckConstraint("result_count >= 0", name="ck_history_result_count"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    session_id: Mapped[str] = mapped_column(ForeignKey("anonymous_sessions.id", ondelete="CASCADE"))
    request: Mapped[dict[str, Any]] = mapped_column(JSON)
    result_count: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
