"""Import a prepared MovieMatch catalog into PostgreSQL in one transaction."""

import argparse
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import create_engine, delete, select, text, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import CATALOG_PREFIXES, CatalogMode, Settings
from app.contracts import Genre, Movie
from app.db.models import GenreRow, MovieGenre, MovieRow

DATA = Path(__file__).resolve().parents[1] / "data"
PROCESSED = Path(__file__).resolve().parents[3] / "data" / "processed"
BATCH_SIZE = 500
MOVIE_FIELDS = set(Movie.model_fields) - {"id", "external_id", "genres"}
LOGGER = logging.getLogger(__name__)


@dataclass
class ImportStats:
    added: int = 0
    updated: int = 0
    unchanged: int = 0


def read_catalog(directory: Path, mode: CatalogMode) -> tuple[list[Movie], list[Genre]]:
    filename = "movies_catalog.json" if mode == "full" else "movies.json"
    movie_path, genre_path = directory / filename, directory / "genres.json"
    if not movie_path.is_file() or not genre_path.is_file():
        raise ValueError(f"Catalog files required in {directory}: {filename} and genres.json. "
                         "Run python -m scripts.preprocess_movies or reuse the prepared catalog before importing.")
    genres = TypeAdapter(list[Genre]).validate_json(genre_path.read_bytes())
    movies = TypeAdapter(list[Movie]).validate_json(movie_path.read_bytes())
    if not movies:
        raise ValueError(f"Catalog contains no movies: {movie_path}")
    slugs = {genre.slug for genre in genres}
    if len(slugs) != len(genres) or any(not genre.name.strip() or len(genre.name) > 100 for genre in genres):
        raise ValueError(f"Catalog contains duplicated genre slugs or invalid genre names: {genre_path}")
    if len({movie.id for movie in movies}) != len(movies) or len({movie.external_id for movie in movies}) != len(movies):
        raise ValueError(f"Catalog contains duplicated movie identifiers: {movie_path}")
    for movie in movies:
        if not movie.external_id.startswith(CATALOG_PREFIXES[mode]) or (
            mode == "full" and not re.fullmatch(r"tmdb:[1-9][0-9]*", movie.external_id)
        ):
            raise ValueError(f"Invalid {mode} external_id: {movie.external_id}")
        if not set(movie.genres).issubset(slugs):
            raise ValueError(f"Unrecognized genre for {movie.external_id}")
    return movies, genres


def import_catalog(db: Session, movies: list[Movie], genres: list[Genre]) -> ImportStats:
    """Insert missing data and update changed rows and genre links for supplied movies."""
    db.execute(text("SELECT pg_advisory_xact_lock(1777431616)"))
    for start in range(0, len(genres), BATCH_SIZE):
        genre_insert = insert(GenreRow).values([genre.model_dump() for genre in genres[start:start + BATCH_SIZE]])
        db.execute(genre_insert.on_conflict_do_update(
            index_elements=[GenreRow.slug], set_={"name": genre_insert.excluded.name},
            where=GenreRow.name.is_distinct_from(genre_insert.excluded.name),
        ))

    stats = ImportStats()
    columns = [getattr(MovieRow, field) for field in sorted(MOVIE_FIELDS)]
    for start in range(0, len(movies), BATCH_SIZE):
        batch = movies[start:start + BATCH_SIZE]
        prior = {row.external_id: row for row in db.execute(
            select(MovieRow.external_id, MovieRow.id, *columns)
            .where(MovieRow.external_id.in_([movie.external_id for movie in batch]))
        )}
        effective_ids = {external_id: row.id for external_id, row in prior.items()}
        existing_links = {(identifier, slug) for identifier, slug in db.execute(
            select(MovieGenre.movie_id, MovieGenre.genre_slug).where(MovieGenre.movie_id.in_(effective_ids.values()))
        )} if prior else set()
        payload, changed = [], set()
        for movie in batch:
            existing = prior.get(movie.external_id)
            fields = movie.model_dump(include=MOVIE_FIELDS)
            if existing is None or any(existing._mapping[key] != value for key, value in fields.items()):
                payload.append(dict(fields, id=existing.id if existing else movie.id, external_id=movie.external_id))
                changed.add(movie.external_id)
        if payload:
            statement = insert(MovieRow).values(payload)
            rows = db.execute(statement.on_conflict_do_update(
                index_elements=[MovieRow.external_id], set_={field: statement.excluded[field] for field in sorted(MOVIE_FIELDS)},
            ).returning(MovieRow.external_id, MovieRow.id))
            effective_ids.update((row.external_id, row.id) for row in rows)

        wanted = {(effective_ids[movie.external_id], slug) for movie in batch for slug in movie.genres}
        added_links, removed_links = wanted - existing_links, existing_links - wanted
        if removed_links:
            db.execute(delete(MovieGenre).where(tuple_(MovieGenre.movie_id, MovieGenre.genre_slug).in_(sorted(removed_links))))
        if added_links:
            db.execute(insert(MovieGenre).values([
                {"movie_id": identifier, "genre_slug": slug} for identifier, slug in sorted(added_links)
            ]).on_conflict_do_nothing())
        changed_links = {identifier for identifier, _ in added_links | removed_links}
        for movie in batch:
            if movie.external_id not in prior:
                stats.added += 1
            elif movie.external_id in changed or effective_ids[movie.external_id] in changed_links:
                stats.updated += 1
            else:
                stats.unchanged += 1
        end = start + len(batch)
        if end == len(movies) or end % 5_000 == 0:
            LOGGER.info("Processed %d/%d movies", end, len(movies))
    return stats


def seed_demo(db: Session) -> ImportStats:
    return import_catalog(db, *read_catalog(DATA, "demo"))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    settings = Settings()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", choices=tuple(CATALOG_PREFIXES), default=settings.catalog_mode)
    parser.add_argument("--input-dir", type=Path, help="directory with catalog JSON files")
    args = parser.parse_args()
    directory = args.input_dir or (PROCESSED if args.catalog == "full" else DATA)
    try:
        movies, genres = read_catalog(directory, args.catalog)
        engine = create_engine(settings.sqlalchemy_url())
        try:
            with Session(engine) as db, db.begin():
                stats = import_catalog(db, movies, genres)
        finally:
            engine.dispose()
    except ValidationError as error:
        parser.exit(1, f"Invalid catalog ({error.error_count()} validation errors). Check the input files.\n")
    except (OSError, ValueError) as error:
        parser.exit(1, f"Catalog import failed: {error}\n")
    except SQLAlchemyError as error:
        sqlstate = getattr(getattr(error, "orig", None), "sqlstate", None)
        parser.exit(1, f"Catalog import could not commit ({type(error).__name__}, SQLSTATE {sqlstate or 'unknown'}). "
                    "Check the database connection, migration state and movie identifiers.\n")
    LOGGER.info("Committed %s catalog: %d added, %d updated, %d unchanged (%d genres)",
                args.catalog, stats.added, stats.updated, stats.unchanged, len(genres))


if __name__ == "__main__":
    main()
