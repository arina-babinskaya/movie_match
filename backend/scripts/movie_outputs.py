"""Typed, contract-compatible and human-readable exports for the MovieMatch pipeline."""

import csv
import json
import random
from collections import Counter
from collections.abc import Iterable
from contextlib import ExitStack
from pathlib import Path
from uuid import UUID, uuid5

import pyarrow as pa
import pyarrow.parquet as pq
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from pydantic import TypeAdapter, ValidationError

from app.catalog.identity import MOVIE_NAMESPACE as NAMESPACE
from app.catalog.parquet import CATALOG_FILE, MOVIE_COLUMNS, movie_from_row
from app.contracts import Genre, Movie
from scripts.movie_dataset_profile import OVERVIEW_BINS, RUNTIME_BINS, VOTES_BINS, bucket
from scripts.movie_dedup import Candidate
from scripts.movie_metadata import nlp_fields

MOVIES = TypeAdapter(list[Movie])
GENRE_CONTRACT = TypeAdapter(list[Genre])
NLP_COLUMNS = tuple("id external_id title genres release_year rating original_language nlp_plot_text nlp_metadata_text nlp_text".split())
LISTS = tuple("genres genre_names genre_names_original cast directors writers keywords production_companies production_countries spoken_languages".split())
SCHEMA = pa.schema([
    *((field, pa.string()) for field in ("id", "external_id")),
    ("tmdb_id", pa.int64()), ("imdb_id", pa.string()), ("source_row", pa.int64()),
    *((field, pa.string()) for field in ("title", "original_title", "overview", "tagline", "status", "original_language", "original_language_source")),
    ("release_date", pa.date32()), ("release_year", pa.int32()), ("adult", pa.bool_()),
    *((field, pa.float64()) for field in ("rating", "tmdb_rating", "imdb_rating", "popularity")),
    *((field, pa.int64()) for field in ("tmdb_vote_count", "imdb_vote_count", "runtime", "revenue", "budget")),
    *((field, pa.string()) for field in ("homepage", "poster_path", "backdrop_path", "poster_url", "backdrop_url")),
    *((field, pa.list_(pa.string())) for field in LISTS),
    *((field, pa.string()) for field in ("nlp_plot_text", "nlp_metadata_text", "nlp_text")),
])
EXTENDED_FILES = frozenset({
    "movies_cleaned.csv", "preprocessing_report.md", "external_id_conflicts.jsonl", "metadata_review.jsonl",
    "source_profile.json", "image_validation_report.csv", "preview.xlsx", "rejected_movies.csv",
    "movies_nlp.jsonl", "movies_catalog.json", "genres.json",
})
OUTPUT_FILES = EXTENDED_FILES | {
    CATALOG_FILE, "contract_conflicts.jsonl", "preprocessing_report.json",
}


def json_text(value: object) -> str:
    # Escaping surrogate code points preserves malformed source bytes in review files.
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode(
        "utf-8", "backslashreplace").decode("utf-8")


def write_json(path: Path, value: object) -> None:
    text = json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2)
    path.write_bytes((text + "\n").encode("utf-8", "backslashreplace"))


def existing_ids(paths: Iterable[Path]) -> dict[str, UUID]:
    """Read IDs from the demonstration catalog or offline exports of the actual database."""
    result: dict[str, UUID] = {}
    reverse: dict[UUID, str] = {}
    for path in paths:
        payload = json.loads(path.read_bytes())
        movies = MOVIES.validate_python(payload["movies"] if isinstance(payload, dict) else payload)
        for movie in movies:
            external, identifier = movie.external_id, movie.id
            if result.get(external, identifier) != identifier or reverse.get(identifier, external) != external:
                raise ValueError(f"Conflicting ID assignments in existing catalog {path}: {external} / {identifier}")
            result[external] = identifier
            reverse[identifier] = external
    return result


def preview_movies(candidates: list[Candidate], size: int, seed: int) -> list[dict]:
    """Sample across vote-count quantiles, including long-tail titles."""
    ranked = sorted((entry.movie for entry in candidates), key=lambda movie: (movie["tmdb_vote_count"], movie["tmdb_id"]))
    count, size = len(ranked), min(size, len(ranked))
    rng = random.Random(seed)
    buckets = min(10, size)
    rows = []
    for i in range(buckets):
        start, stop = count * i // buckets, count * (i + 1) // buckets
        quota = size * (i + 1) // buckets - size * i // buckets
        rows.extend(rng.sample(ranked[start:stop], quota))
    return sorted(rows, key=lambda movie: (-movie["tmdb_vote_count"], movie["tmdb_id"]))


def export_preview(path: Path, rows: list[dict]) -> int:
    columns = (
        ("ID", "id", 39), ("Название", "title", 38), ("Оригинальное название", "original_title", 33),
        ("Год выпуска", "release_year", 17), ("Рейтинг TMDB", "rating", 17), ("Оценок TMDB", "tmdb_vote_count", 17),
        ("Рейтинг IMDb", "imdb_rating", 17), ("Жанры", "genre_names", 38), ("Актёры", "cast", 64),
        ("Режиссёры", "directors", 38), ("Описание", "overview", 82), ("Постер", "poster_url", 66),
        ("Фоновое изображение", "backdrop_url", 66), ("NLP-текст", "nlp_text", 86),
    )
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Фильмы"
    sheet.freeze_panes = "A2"
    sheet.sheet_view.showGridLines = False
    sheet.append([label for label, _, _ in columns])
    sheet.row_dimensions[1].height = 26
    for index, (_, _, width) in enumerate(columns, 1):
        cell = sheet.cell(1, index)
        cell.font = Font(name="Calibri", color="FFFFFF", bold=True)
        cell.fill = PatternFill("solid", fgColor="213653")
        cell.alignment = Alignment(vertical="center")
        sheet.column_dimensions[get_column_letter(index)].width = width
    truncated_cells = 0
    for row_number, movie in enumerate(rows, 2):
        sheet.row_dimensions[row_number].height = 66
        for column, (_, field, _) in enumerate(columns, 1):
            value = movie[field]
            if isinstance(value, list):
                value = ", ".join(value)
            if isinstance(value, str) and len(value) > 32_767:
                value = value[:32_766] + "…"
                truncated_cells += 1
            cell = sheet.cell(row_number, column, value)
            if isinstance(value, str):
                cell.data_type = "s"  # Dataset values must remain text even when they begin with '='.
            if value and field in {"poster_url", "backdrop_url"}:
                cell.hyperlink = value
                cell.style = "Hyperlink"
            if field in {"rating", "imdb_rating"}:
                cell.number_format = "0.000" if field == "rating" else "0.0"
            cell.alignment = Alignment(vertical="top", wrap_text=isinstance(value, str))
            if row_number % 2 == 0:
                cell.fill = PatternFill("solid", fgColor="F1F5FA")
    sheet.auto_filter.ref = sheet.dimensions
    workbook.save(path)
    return truncated_cells


class OutputProfile:
    def __init__(self) -> None:
        self.missing: Counter = Counter()
        self.distributions = {name: Counter() for name in (
            "rating", "imdb_rating", "tmdb_vote_count", "imdb_vote_count", "release_year", "original_language",
            "runtime", "genres", "overview_length", "nlp_plot_text_length", "nlp_metadata_text_length", "nlp_text_length",
        )}

    def observe(self, movie: dict) -> None:
        for field, value in movie.items():
            self.missing[field] += value is None or value == [] or value == ""
        for field in ("rating", "imdb_rating", "release_year", "original_language"):
            if movie[field] is not None:
                value = int(movie[field]) if field in {"rating", "imdb_rating"} else movie[field]
                self.distributions[field][str(value)] += 1
        self.distributions["genres"].update(movie["genres"])
        for field, bounds in (("tmdb_vote_count", VOTES_BINS), ("imdb_vote_count", VOTES_BINS), ("runtime", RUNTIME_BINS)):
            if movie[field] is not None:
                self.distributions[field][bucket(movie[field], bounds)] += 1
        for field in ("overview", "nlp_plot_text", "nlp_metadata_text", "nlp_text"):
            self.distributions[field + "_length"][bucket(len(movie[field]), OVERVIEW_BINS)] += 1


def export_movies(directory: Path, candidates: list[Candidate], ids: dict[str, UUID],
                  preview_size: int | None, seed: int, genre_names: dict[str, str], *, extended_export: bool) -> dict:
    profile = OutputProfile()
    reserved = {identifier: external for external, identifier in ids.items()}
    saved_ids: set[UUID] = set()
    accepted = preserved_ids = 0
    candidates.sort(key=lambda candidate: candidate.movie["tmdb_id"])
    with ExitStack() as stack:
        csv_output = nlp = compatible = None
        if extended_export:
            csv_stream = stack.enter_context((directory / "movies_cleaned.csv").open("w", encoding="utf-8-sig", newline=""))
            csv_output = csv.writer(csv_stream)
            csv_output.writerow(SCHEMA.names)
            nlp = stack.enter_context((directory / "movies_nlp.jsonl").open("w", encoding="utf-8", newline="\n"))
            compatible = stack.enter_context((directory / "movies_catalog.json").open("w", encoding="utf-8", newline="\n"))
            compatible.write("[\n")
        parquet = stack.enter_context(pq.ParquetWriter(directory / CATALOG_FILE, SCHEMA, compression="zstd"))
        conflicts = stack.enter_context((directory / "contract_conflicts.jsonl").open("w", encoding="utf-8", newline="\n"))
        group: list[dict] = []
        for candidate in candidates:
            movie = candidate.movie
            external = f"tmdb:{movie['tmdb_id']}"
            assigned = ids.get(external) or uuid5(NAMESPACE, external)
            if assigned in saved_ids or reserved.get(assigned, external) != external:
                raise ValueError(f"UUID collision for {external}: {assigned}")
            saved_ids.add(assigned)
            preserved_ids += external in ids
            movie.update(id=str(assigned), external_id=external, **nlp_fields(movie))
            if not set(movie["genres"]).issubset(genre_names):
                raise ValueError(f"Missing canonical genre for {external}")
            try:
                contract = movie_from_row(movie)
            except ValidationError as error:
                conflicts.write(json_text({"id": str(assigned), "external_id": external, "source_row": movie["source_row"],
                                           "errors": error.errors(include_context=False, include_input=False),
                                           "projection": {field: movie[field] for field in MOVIE_COLUMNS}}) + "\n")
            else:
                if compatible is not None:
                    if accepted:
                        compatible.write(",\n")
                    compatible.write(contract.model_dump_json())
                accepted += 1
            if csv_output is not None:
                csv_output.writerow([json_text(movie[field]) if field in LISTS else movie[field] for field in SCHEMA.names])
            if nlp is not None:
                nlp.write(json_text({field: movie[field] for field in NLP_COLUMNS}) + "\n")
            profile.observe(movie)
            group.append(movie)
            if len(group) == 2_048:
                parquet.write_table(pa.Table.from_pylist(group, schema=SCHEMA))
                group.clear()
        if group:
            parquet.write_table(pa.Table.from_pylist(group, schema=SCHEMA))
        if compatible is not None:
            compatible.write("\n]\n")

    if pq.read_metadata(directory / CATALOG_FILE).num_rows != len(candidates):
        raise ValueError("Parquet export failed the retained row count check")
    if not extended_export and accepted == len(candidates):
        (directory / "contract_conflicts.jsonl").unlink()
    genre_catalog = GENRE_CONTRACT.validate_python([{"slug": slug, "name": name} for slug, name in sorted(genre_names.items())])
    if extended_export:
        catalog = MOVIES.validate_json((directory / "movies_catalog.json").read_bytes())
        if len(catalog) != accepted or len({movie.id for movie in catalog}) != accepted:
            raise ValueError("Movie contract export failed count or uniqueness check")
        write_json(directory / "genres.json", [genre.model_dump() for genre in genre_catalog])
    preview_count = truncations = 0
    if preview_size is not None:
        rows = preview_movies(candidates, preview_size, seed)
        preview_count = len(rows)
        truncations = export_preview(directory / "preview.xlsx", rows)
    return {
        "compatible_catalog_rows": accepted, "contract_conflicts": len(candidates) - accepted,
        "reused_existing_uuids": preserved_ids, "genres_in_dictionary": len(genre_catalog),
        "preview_rows": preview_count, "excel_truncated_cells": truncations,
        "missing": {field: {"count": count, "percent": round(100 * count / max(len(candidates), 1), 4)}
                    for field, count in profile.missing.items()},
        "distributions": profile.distributions,
    }
