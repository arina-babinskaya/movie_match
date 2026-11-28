"""Import a prepared catalogue in one PostgreSQL transaction."""
import argparse
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.catalog.genres import GENRE_NAMES
from app.catalog.identity import canonical_external_id, stable_movie_uuid
from app.catalog.prepare import PreparedMovie
from app.config import Settings
from app.db.repositories import CATALOG_WRITE_LOCK, adopt_legacy_ids

# A verified TMDB/IMDb pair may adopt an existing demo UUID. Never merge two existing rows.
DEMO_IDENTITIES = {
    "demo:interstellar": ("tmdb:movie:157336", "tt0816692"),
    "demo:arrival": ("tmdb:movie:329865", "tt2543164"),
    "demo:spirited-away": ("tmdb:movie:129", "tt0245429"),
    "demo:before-sunrise": ("tmdb:movie:76", "tt0112471"),
    "demo:stalker": ("tmdb:movie:1398", "tt0079944"),
    "demo:wall-e": ("tmdb:movie:10681", "tt0910970"),
}
METADATA = (
    "title", "original_title", "overview", "release_year", "rating", "poster_url",
    "backdrop_url", "content_type", "imdb_id", "original_language",
)
COLUMNS = ("id", "external_id", *METADATA)


def import_catalog(db: Session, source: Path) -> int:
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": CATALOG_WRITE_LOCK})
    db.execute(text("""
        CREATE TEMP TABLE catalog_stage (LIKE movies INCLUDING DEFAULTS, genres varchar(50)[] NOT NULL)
        ON COMMIT DROP
    """))
    db.execute(text("ALTER TABLE catalog_stage ADD PRIMARY KEY (external_id)"))
    count = 0
    seen_genres: set[str] = set()
    driver = db.connection().connection.driver_connection
    with source.open(encoding="utf-8") as stream, driver.cursor() as cursor:
        with cursor.copy(f"COPY catalog_stage ({', '.join(COLUMNS)}, genres) FROM STDIN") as copy:
            for line in stream:
                if not line.strip():
                    continue
                movie = PreparedMovie.model_validate_json(line)
                external_id = canonical_external_id(movie.external_id)
                movie = movie.model_copy(update={"id": stable_movie_uuid(external_id), "external_id": external_id})
                copy.write_row((*[getattr(movie, col) for col in COLUMNS], movie.genres))
                count += 1
                seen_genres.update(movie.genres)
    if not count:
        raise ValueError("Prepared catalogue is empty")
    db.execute(text("ANALYZE catalog_stage"))
    adopt_legacy_ids(db, text("SELECT external_id FROM catalog_stage"))

    for previous, (external_id, imdb_id) in DEMO_IDENTITIES.items():
        db.execute(text("""
            UPDATE movies AS demo SET external_id = incoming.external_id
            FROM catalog_stage AS incoming
            WHERE demo.external_id = :previous AND incoming.external_id = :external_id
              AND incoming.imdb_id = :imdb_id
              AND NOT EXISTS (SELECT 1 FROM movies WHERE external_id = :external_id)
        """), {"previous": previous, "external_id": canonical_external_id(external_id), "imdb_id": imdb_id})

    assignments = ", ".join(f"{column} = EXCLUDED.{column}" for column in METADATA)
    current = ", ".join(f"movies.{column}" for column in METADATA)
    incoming = ", ".join(f"EXCLUDED.{column}" for column in METADATA)
    columns = ", ".join(COLUMNS)
    db.execute(text(f"""
        INSERT INTO movies ({columns}) SELECT {columns} FROM catalog_stage
        ON CONFLICT (external_id) DO UPDATE SET {assignments}
        WHERE ({current}) IS DISTINCT FROM ({incoming})
    """))
    if seen_genres:
        db.execute(text("INSERT INTO genres (slug, name) VALUES (:slug, :name) ON CONFLICT DO NOTHING"), [
            {"slug": slug, "name": GENRE_NAMES.get(slug, slug.replace("-", " ").title())}
            for slug in sorted(seen_genres)
        ])
    # Limit replacements to imported records. Other catalogue and visitor data are untouched.
    db.execute(text("""
        DELETE FROM movie_genres AS link
        USING movies AS m JOIN catalog_stage AS incoming USING (external_id)
        WHERE link.movie_id = m.id AND NOT (link.genre_slug = ANY(incoming.genres))
    """))
    db.execute(text("""
        INSERT INTO movie_genres (movie_id, genre_slug)
        SELECT m.id, unnest(incoming.genres)
        FROM movies AS m JOIN catalog_stage AS incoming USING (external_id)
        ON CONFLICT DO NOTHING
    """))
    db.execute(text("DROP TABLE catalog_stage"))
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalogue", type=Path)
    args = parser.parse_args()
    engine = create_engine(Settings().sqlalchemy_url())
    try:
        with Session(engine) as session, session.begin():
            count = import_catalog(session, args.catalogue)
    finally:
        engine.dispose()
    print(f"Imported or confirmed {count:,} catalogue entries")


if __name__ == "__main__":
    main()
