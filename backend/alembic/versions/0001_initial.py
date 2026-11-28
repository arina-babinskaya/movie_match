"""Create the catalog and anonymous visitor tables."""
import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "movies",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("external_id", sa.String(200), nullable=False, unique=True),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("original_title", sa.String(500)),
        sa.Column("overview", sa.Text()),
        sa.Column("release_year", sa.Integer()),
        sa.Column("rating", sa.Float()),
        sa.Column("poster_url", sa.String(2048)),
        sa.Column("original_language", sa.String(3)),
        sa.CheckConstraint("release_year BETWEEN 1870 AND 2200", name="ck_movies_year"),
        sa.CheckConstraint("rating BETWEEN 0 AND 10", name="ck_movies_rating"),
    )
    op.create_table(
        "genres",
        sa.Column("slug", sa.String(50), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
    )
    op.create_table(
        "anonymous_sessions",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "movie_genres",
        sa.Column("movie_id", sa.Uuid(), sa.ForeignKey("movies.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("genre_slug", sa.String(50), sa.ForeignKey("genres.slug", ondelete="CASCADE"), primary_key=True),
    )
    op.create_index("ix_movie_genres_genre_slug", "movie_genres", ["genre_slug"])
    op.create_table(
        "favorites",
        sa.Column("session_id", sa.String(64), sa.ForeignKey("anonymous_sessions.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("movie_id", sa.Uuid(), sa.ForeignKey("movies.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_favorites_movie_id", "favorites", ["movie_id"])
    op.create_index("ix_favorites_session_created", "favorites", ["session_id", "created_at"])
    op.create_table(
        "search_history",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("session_id", sa.String(64), sa.ForeignKey("anonymous_sessions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("request", sa.JSON(), nullable=False),
        sa.Column("result_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("result_count BETWEEN 0 AND 50", name="ck_history_result_count"),
    )
    op.create_index("ix_history_session_created", "search_history", ["session_id", "created_at"])


def downgrade() -> None:
    for table in ("search_history", "favorites", "movie_genres", "anonymous_sessions", "genres", "movies"):
        op.drop_table(table)
