"""Normalize the supplied TMDB movie / IMDb CSV into a streaming JSONL catalogue."""
import argparse
import csv
import json
import re
from collections import Counter
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import ValidationError

from app.catalog.genres import genre_slug
from app.contracts import CatalogMovie

TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p/w500"
SOURCE = "tmdb:movie:"
COLUMNS = {
    "id", "title", "original_title", "overview", "genres", "release_date", "vote_average",
    "vote_count", "original_language", "poster_path", "backdrop_path", "tconst",
}
NULLS = {"", "none", "null", "nan", "<na>", "na", "n/a", "nat"}


class PreparedMovie(CatalogMovie):
    imdb_id: str | None = None


def clean(value: object) -> str | None:
    if value is None:
        return None
    value = str(value).strip()
    return None if value.casefold() in NULLS else value


def http_url(value: str) -> bool:
    try:
        parts = urlsplit(value)
        return parts.scheme in {"http", "https"} and bool(parts.hostname) and not any(c.isspace() for c in value)
    except ValueError:
        return False


def normalize_image_url(value: object, base: str = TMDB_IMAGE_BASE) -> str | None:
    path = clean(value)
    if path is None:
        return None
    if http_url(path):
        return path
    if re.fullmatch(r"/?(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.[A-Za-z0-9]+", path):
        return f"{base.rstrip('/')}/{path.lstrip('/')}"
    return None


def normalize_genres(value: str | None) -> list[str]:
    return sorted({
        slug for chunk in (value or "").split(",")
        if (name := clean(chunk)) and 0 < len(slug := genre_slug(name)) <= 50
    })


def stable_uuid(external_id: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"moviematch:{external_id}")


def release_year(value: str | None) -> int | None:
    try:
        year = date.fromisoformat(value or "").year
    except ValueError:
        return None
    return year if 1870 <= year <= 2200 else None


def tmdb_rating(value: str | None, votes: str | None) -> float | None:
    try:
        score = float(value or "")
        if int(votes or "") > 0 and 0 <= score <= 10:
            return score
    except ValueError:
        pass
    return None


def prepare_catalog(source: Path, output: Path, image_base: str = TMDB_IMAGE_BASE) -> dict:
    if source.resolve() == output.resolve():
        raise ValueError("Source and output must be different files")
    if not http_url(image_base) or urlsplit(image_base).query or urlsplit(image_base).fragment:
        raise ValueError("Image base must be an HTTP(S) URL without query or fragment")
    counts: Counter = Counter()
    missing: Counter = Counter()
    genres: Counter = Counter()
    seen: set[str] = set()
    temp_path = None
    try:
        with source.open(encoding="utf-8-sig", newline="") as raw:
            reader = csv.DictReader(raw)
            headers = reader.fieldnames or []
            if COLUMNS - set(headers) or len(headers) != len(set(headers)):
                raise ValueError(f"Unexpected CSV schema; missing columns: {sorted(COLUMNS - set(headers))}")
            output.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=output.parent, delete=False) as prepared:
                temp_path = Path(prepared.name)
                for row in reader:
                    counts["read"] += 1
                    if None in row or any(row[key] is None for key in COLUMNS):
                        counts["rejected_shape"] += 1
                        continue
                    tmdb_id, title = clean(row["id"]), clean(row["title"])
                    if not tmdb_id or not re.fullmatch(r"[1-9][0-9]{0,17}", tmdb_id):
                        counts["rejected_id"] += 1
                        continue
                    if tmdb_id in seen:
                        counts["duplicate_id"] += 1
                        continue
                    if not title or len(title) > 500:
                        counts["rejected_title"] += 1
                        continue
                    ext = SOURCE + tmdb_id
                    imdb = clean(row["tconst"])
                    language = (clean(row["original_language"]) or "").lower()
                    try:
                        movie = PreparedMovie(
                            id=stable_uuid(ext), external_id=ext, title=title,
                            original_title=clean(row["original_title"]), overview=clean(row["overview"]),
                            genres=normalize_genres(row["genres"]), release_year=release_year(row["release_date"]),
                            rating=tmdb_rating(row["vote_average"], row["vote_count"]),
                            poster_url=normalize_image_url(row["poster_path"], image_base),
                            backdrop_url=normalize_image_url(row["backdrop_path"], image_base),
                            original_language=language if re.fullmatch(r"[a-z]{2,3}", language) else None,
                            content_type="movie", imdb_id=imdb if imdb and re.fullmatch(r"tt[0-9]+", imdb) else None,
                        )
                    except ValidationError:
                        counts["rejected_validation"] += 1
                        continue
                    prepared.write(movie.model_dump_json(exclude={"cached_poster_url", "cached_backdrop_url"}) + "\n")
                    seen.add(tmdb_id)
                    counts["written"] += 1
                    genres.update(movie.genres)
                    for field in ("overview", "genres", "release_year", "rating", "poster_url", "backdrop_url",
                                  "original_title", "original_language", "imdb_id"):
                        if getattr(movie, field) is None or getattr(movie, field) == []:
                            missing[field] += 1
                    for column, url in (("poster_path", movie.poster_url), ("backdrop_path", movie.backdrop_url)):
                        original = clean(row[column])
                        if url and url != original:
                            counts[f"rewritten_{column}"] += 1
                        if original and not url:
                            counts[f"invalid_{column}"] += 1
            if not counts["written"]:
                raise ValueError("No valid catalogue records")
            temp_path.chmod(0o644)
            temp_path.replace(output)
    finally:
        if temp_path:
            temp_path.unlink(missing_ok=True)
    return {"columns": headers, "counts": dict(counts), "missing": dict(missing), "genres": dict(genres)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--image-base", default=TMDB_IMAGE_BASE)
    args = parser.parse_args()
    report = prepare_catalog(args.input, args.output, args.image_base)
    report_path = args.output.with_suffix(".report.json")
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
