"""Import a prepared MovieMatch catalog into PostgreSQL in one transaction."""

import argparse
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid5

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import bindparam, create_engine, delete, select, text, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.catalog.genres import GENRE_NAMES
from app.catalog.identity import MOVIE_NAMESPACE
from app.catalog.parquet import (
    CATALOG_FILE, DETAIL_COLUMNS, MOVIE_COLUMNS, PROCESSED, PreparedMovie, details_from_row, movie_from_row, parquet_rows,
    source_genre_order,
)
from app.catalog.titles import title_key
from app.config import CATALOG_PREFIXES, CatalogMode, Settings
from app.contracts import Genre, Movie
from app.db.models import GenreRow, MovieGenre, MovieRow
from app.db.repositories import CATALOG_WRITE_LOCK, adopt_legacy_ids

DATA = Path(__file__).resolve().parents[1] / "data"
BATCH_SIZE = 500
MOVIE_FIELDS = set(Movie.model_fields) - {"id", "external_id", "genres"}
METADATA_FIELDS = {"backdrop_url", "content_type", "imdb_id", "details"}
TITLE_FIELDS = {"title_key", "original_title_key"}
LOGGER = logging.getLogger(__name__)


@dataclass
class ImportStats:
    added: int = 0
    updated: int = 0
    unchanged: int = 0


def read_catalog(directory: Path, mode: CatalogMode) -> tuple[list[Movie], list[Genre]]:
    if mode == "full":
        movie_path = directory / CATALOG_FILE
        if not movie_path.is_file():
            raise ValueError(f"Missing prepared catalog: {movie_path}. Run python -m scripts.preprocess_movies "
                             "or reuse the prepared Parquet catalog before importing.")
        movies, names, conflicts = [], {}, 0
        for row in parquet_rows(movie_path, (*MOVIE_COLUMNS, "genre_names", "backdrop_url", "imdb_id"),
                                optional=(*DETAIL_COLUMNS.values(), "genre_names_original")):
            try:
                movie = movie_from_row(row)
            except ValidationError:
                # The preprocessor keeps contract conflicts in Parquet for diagnostics.
                conflicts += 1
                continue
            movies.append(PreparedMovie(**movie.model_dump(), backdrop_url=row["backdrop_url"], imdb_id=row["imdb_id"],
                                        details=details_from_row(row), genre_order=source_genre_order(row)))
            labels = row["genre_names"]
            if not isinstance(labels, list) or len(labels) != len(movie.genres):
                raise ValueError(f"Genre labels do not match slugs for {movie.external_id}")
            for slug, name in zip(movie.genres, labels, strict=True):
                names.setdefault(slug, GENRE_NAMES.get(slug, name))
        if conflicts:
            LOGGER.warning("Skipped %s catalog rows incompatible with the Movie contract", conflicts)
        genres = [Genre(slug=slug, name=name) for slug, name in sorted(names.items())]
    else:
        movie_path = directory / "movies.json"
        genres = TypeAdapter(list[Genre]).validate_json((directory / "genres.json").read_bytes())
        movies = TypeAdapter(list[Movie]).validate_json(movie_path.read_bytes())
    if not movies:
        raise ValueError(f"Catalog contains no movies: {movie_path}")
    slugs = {genre.slug for genre in genres}
    if len(slugs) != len(genres) or any(not genre.name.strip() or len(genre.name) > 100 for genre in genres):
        raise ValueError(f"Catalog contains duplicated genre slugs or invalid genre names: {directory}")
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


def metadata_payload(movie: PreparedMovie) -> dict:
    result = movie.details.model_dump(mode="json", exclude_defaults=True) if movie.details else {}
    if movie.genre_order:
        result["genre_order"] = movie.genre_order
    return result


def import_catalog(db: Session, movies: list[Movie], genres: list[Genre]) -> ImportStats:
    """Insert missing data and update changed rows and genre links for supplied movies."""
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": CATALOG_WRITE_LOCK})
    for start in range(0, len(genres), BATCH_SIZE):
        genre_insert = insert(GenreRow).values([genre.model_dump() for genre in genres[start:start + BATCH_SIZE]])
        db.execute(genre_insert.on_conflict_do_update(
            index_elements=[GenreRow.slug], set_={"name": genre_insert.excluded.name},
            where=GenreRow.name.is_distinct_from(genre_insert.excluded.name),
        ))

    stats = ImportStats()
    fields_to_update = sorted(MOVIE_FIELDS | METADATA_FIELDS | TITLE_FIELDS)
    columns = [getattr(MovieRow, field) for field in fields_to_update]
    for start in range(0, len(movies), BATCH_SIZE):
        batch = movies[start:start + BATCH_SIZE]
        full_ids = [movie.external_id for movie in batch if movie.external_id.startswith(CATALOG_PREFIXES["full"])]
        if full_ids:
            adopt_legacy_ids(db, full_ids)
        prior = {row.external_id: row for row in db.execute(
            select(MovieRow.external_id, MovieRow.id, *columns)
            .where(MovieRow.external_id.in_([movie.external_id for movie in batch]))
        )}
        effective_ids = {external_id: row.id for external_id, row in prior.items()}
        demo_ids = [movie.id for movie in batch if movie.external_id.startswith(CATALOG_PREFIXES["demo"])]
        adopted = set(db.scalars(select(MovieRow.id).where(
            MovieRow.id.in_(demo_ids), MovieRow.external_id.startswith(CATALOG_PREFIXES["full"]),
        ))) if demo_ids else set()
        existing_links = {(identifier, slug) for identifier, slug in db.execute(
            select(MovieGenre.movie_id, MovieGenre.genre_slug).where(MovieGenre.movie_id.in_(effective_ids.values()))
        )} if prior else set()
        payload, changed = [], set()
        for movie in batch:
            existing = prior.get(movie.external_id)
            fields = movie.model_dump(include=MOVIE_FIELDS)
            fields.update({field: existing._mapping[field] if existing else None for field in METADATA_FIELDS})
            fields["title_key"] = title_key(movie.title)
            fields["original_title_key"] = title_key(movie.original_title)
            if isinstance(movie, PreparedMovie):
                fields.update(movie.model_dump(mode="json", include=METADATA_FIELDS - {"details"}, exclude_none=True))
                if details := metadata_payload(movie):
                    fields["details"] = (fields["details"] or {}) | details
                if fields["content_type"] is None:
                    fields["content_type"] = "movie"
            if existing is None or any(existing._mapping[key] != value for key, value in fields.items()):
                movie_id = uuid5(MOVIE_NAMESPACE, movie.external_id) if movie.id in adopted else movie.id
                payload.append(dict(fields, id=existing.id if existing else movie_id, external_id=movie.external_id))
                changed.add(movie.external_id)
        if payload:
            statement = insert(MovieRow).values(payload)
            rows = db.execute(statement.on_conflict_do_update(
                index_elements=[MovieRow.external_id], set_={field: statement.excluded[field] for field in fields_to_update},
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


def backfill_details(db: Session, movies: list[Movie]) -> int:
    """Refresh only JSONB metadata on existing full catalogue rows."""
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": CATALOG_WRITE_LOCK})
    table = MovieRow.__table__
    statement = table.update().where(table.c.id == bindparam("target_id")).values(
        details=bindparam("new_details", type_=table.c.details.type),
    )
    changed = 0
    for start in range(0, len(movies), BATCH_SIZE):
        metadata = {}
        for movie in movies[start:start + BATCH_SIZE]:
            if not isinstance(movie, PreparedMovie):
                continue
            if not re.fullmatch(r"tmdb:[1-9][0-9]*", movie.external_id):
                continue
            if details := metadata_payload(movie):
                metadata[movie.external_id] = details
                metadata[movie.external_id.replace("tmdb:", "tmdb:movie:", 1)] = details
        if not metadata:
            continue
        changes = []
        for row in db.execute(select(table.c.id, table.c.external_id, table.c.details).where(
            table.c.external_id.in_(metadata)
        )):
            before = row.details or {}
            after = before | metadata[row.external_id]
            if before != after:
                changes.append({"target_id": row.id, "new_details": after})
        if changes:
            db.execute(statement, changes)
            changed += len(changes)
    return changed


def seed_demo(db: Session) -> ImportStats:
    return import_catalog(db, *read_catalog(DATA, "demo"))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    settings = Settings()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", choices=tuple(CATALOG_PREFIXES), default=settings.catalog_mode)
    parser.add_argument("--input-dir", type=Path, help="directory with the full Parquet catalog or demo JSON fixtures")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--details-only", action="store_true", help="refresh metadata of existing full catalogue rows")
    mode.add_argument("--if-empty", action="store_true", help="skip import when the selected catalog already has movies")
    args = parser.parse_args()
    if args.details_only and args.catalog != "full":
        parser.error("--details-only requires --catalog full")
    directory = args.input_dir or (PROCESSED if args.catalog == "full" else DATA)
    try:
        engine = create_engine(settings.sqlalchemy_url())
        try:
            with Session(engine) as db, db.begin():
                if args.if_empty:
                    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": CATALOG_WRITE_LOCK})
                    prefix = CATALOG_PREFIXES[args.catalog]
                    if db.scalar(select(MovieRow.id).where(MovieRow.external_id.startswith(prefix)).limit(1)) is not None:
                        LOGGER.info("Using existing %s catalog", args.catalog)
                        return
                movies, genres = read_catalog(directory, args.catalog)
                if args.details_only:
                    changed = backfill_details(db, movies)
                else:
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
    if args.details_only:
        LOGGER.info("Updated details for %d existing movies", changed)
    else:
        LOGGER.info("Committed %s catalog: %d added, %d updated, %d unchanged (%d genres)",
                    args.catalog, stats.added, stats.updated, stats.unchanged, len(genres))


if __name__ == "__main__":
    main()
