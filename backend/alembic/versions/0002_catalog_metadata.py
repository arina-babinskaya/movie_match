"""Add optional metadata for the imported catalogue."""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("movies", sa.Column("backdrop_url", sa.String(2048), nullable=True))
    op.add_column("movies", sa.Column("content_type", sa.String(6), nullable=True))
    op.add_column("movies", sa.Column("imdb_id", sa.String(32), nullable=True))
    op.create_check_constraint("ck_movies_content_type", "movies", "content_type IN ('movie', 'series')")


def downgrade() -> None:
    op.drop_constraint("ck_movies_content_type", "movies", type_="check")
    for column in ("imdb_id", "content_type", "backdrop_url"):
        op.drop_column("movies", column)
