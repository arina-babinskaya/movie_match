"""Add indexed title keys and optional detail metadata."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from app.catalog.titles import title_key

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("movies", sa.Column("title_key", sa.Text()))
    op.add_column("movies", sa.Column("original_title_key", sa.Text()))
    op.add_column("movies", sa.Column("details", JSONB()))
    if op.get_context().as_sql:
        raise RuntimeError("Revision 0003 needs a database connection to backfill Unicode title keys")
    connection = op.get_bind()
    after = None
    while True:
        rows = connection.execute(sa.text(
            "SELECT id, title, original_title FROM movies WHERE (:after IS NULL OR id > CAST(:after AS uuid)) "
            "ORDER BY id LIMIT 2000"
        ).bindparams(sa.bindparam("after", type_=sa.Uuid())), {"after": after}).all()
        if not rows:
            break
        connection.execute(sa.text(
            "UPDATE movies SET title_key = :title_key, original_title_key = :original_key WHERE id = :id"
        ), [{"id": row.id, "title_key": title_key(row.title), "original_key": title_key(row.original_title)}
            for row in rows])
        after = rows[-1].id
    op.create_index("ix_movies_title_key", "movies", ["title_key"], postgresql_using="hash")
    op.create_index("ix_movies_original_title_key", "movies", ["original_title_key"], postgresql_using="hash")
    op.drop_constraint("ck_history_result_count", "search_history", type_="check")
    op.create_check_constraint("ck_history_result_count", "search_history", "result_count >= 0")


def downgrade() -> None:
    op.drop_constraint("ck_history_result_count", "search_history", type_="check")
    op.create_check_constraint("ck_history_result_count", "search_history", "result_count BETWEEN 0 AND 50")
    op.drop_index("ix_movies_original_title_key", table_name="movies")
    op.drop_index("ix_movies_title_key", table_name="movies")
    for column in ("details", "original_title_key", "title_key"):
        op.drop_column("movies", column)
