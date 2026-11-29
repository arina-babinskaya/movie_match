"""Shared paths and Movie projection for the canonical prepared catalog."""

from collections.abc import Iterable, Iterator
from pathlib import Path

from app.contracts import ContentType, ImageURL, Movie

PROCESSED = Path(__file__).resolve().parents[3] / "data" / "processed"
CATALOG_FILE = "movies_cleaned.parquet"
MOVIE_COLUMNS = tuple(Movie.model_fields)


class PreparedMovie(Movie):
    backdrop_url: ImageURL | None = None
    content_type: ContentType | None = None
    imdb_id: str | None = None


def movie_from_row(row: dict) -> Movie:
    return Movie.model_validate({field: row[field] for field in MOVIE_COLUMNS})


def parquet_rows(path: Path, columns: Iterable[str]) -> Iterator[dict]:
    try:
        from pyarrow.parquet import ParquetFile
    except ImportError as error:
        raise ValueError("Install requirements-data.txt to read the prepared Parquet catalog") from error
    parquet = ParquetFile(path)
    columns = list(columns)
    missing = set(columns) - set(parquet.schema_arrow.names)
    if missing:
        raise ValueError(f"Missing catalog columns in {path}: {', '.join(sorted(missing))}")
    for batch in parquet.iter_batches(columns=columns, batch_size=2048):
        yield from batch.to_pylist()
