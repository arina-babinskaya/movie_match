"""Shared paths and Movie projection for the canonical prepared catalog."""

from collections.abc import Iterable, Iterator
from pathlib import Path

from pydantic import Field

from app.catalog.genres import genre_slug
from app.contracts import ContentType, ImageURL, Movie, MovieMetadata, Slug

PROCESSED = Path(__file__).resolve().parents[3] / "data" / "processed"
CATALOG_FILE = "movies_cleaned.parquet"
MOVIE_COLUMNS = tuple(Movie.model_fields)
DETAIL_COLUMNS = {
    "release_date": "release_date", "runtime": "runtime", "vote_count": "tmdb_vote_count",
    "tagline": "tagline", "cast": "cast", "directors": "directors", "writers": "writers",
    "production_countries": "production_countries", "production_companies": "production_companies",
    "spoken_languages": "spoken_languages", "keywords": "keywords", "imdb_rating": "imdb_rating",
    "imdb_vote_count": "imdb_vote_count", "status": "status", "budget": "budget", "revenue": "revenue",
    "homepage": "homepage",
}


class PreparedMovie(Movie):
    backdrop_url: ImageURL | None = None
    content_type: ContentType | None = None
    imdb_id: str | None = None
    details: MovieMetadata | None = None
    genre_order: list[Slug] = Field(default_factory=list)


def movie_from_row(row: dict) -> Movie:
    return Movie.model_validate({field: row[field] for field in MOVIE_COLUMNS})


def details_from_row(row: dict) -> MovieMetadata | None:
    fields = {field: row[column] for field, column in DETAIL_COLUMNS.items() if row.get(column) is not None}
    # TMDB uses zero for unavailable financial figures.
    for field in ("budget", "revenue"):
        if fields.get(field) == 0:
            fields.pop(field)

    details = MovieMetadata.model_validate(fields)
    return details if details.model_dump(exclude_defaults=True) else None


def source_genre_order(row: dict) -> list[Slug]:
    genres = row.get("genres") or ()
    available = set(genres)
    by_name = {name.casefold(): slug for slug, name in zip(genres, row.get("genre_names") or ())}
    return list(dict.fromkeys(
        slug for name in (row.get("genre_names_original") or ())
        if (slug := by_name.get(name.casefold()) or genre_slug(name)) in available
    ))


def parquet_rows(
    path: Path, columns: Iterable[str], *, optional: Iterable[str] = ()
) -> Iterator[dict]:
    try:
        from pyarrow.parquet import ParquetFile
    except ImportError as error:
        raise ValueError("Install requirements-data.txt to read the prepared Parquet catalog") from error
    parquet = ParquetFile(path)
    columns = list(columns)
    missing = set(columns) - set(parquet.schema_arrow.names)
    if missing:
        raise ValueError(f"Missing catalog columns in {path}: {', '.join(sorted(missing))}")
    columns.extend(column for column in optional if column in parquet.schema_arrow.names and column not in columns)
    for batch in parquet.iter_batches(columns=columns, batch_size=2048):
        yield from batch.to_pylist()
