"""Chunked, loss-aware reading and profiling of the MovieMatch source CSV."""

import csv
import hashlib
import json
import math
import re
from collections import Counter
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pandas as pd

SOURCE_COLUMNS = tuple(
    "id title vote_average vote_count status release_date revenue runtime adult backdrop_path budget "
    "homepage tconst original_language original_title overview popularity poster_path tagline genres "
    "production_companies production_countries spoken_languages keywords directors writers averageRating "
    "numVotes cast".split()
)
LIST_COLUMNS = tuple(
    "genres cast directors writers keywords production_companies production_countries spoken_languages".split()
)
PLACEHOLDERS = frozenset({"", "none", "null", "nan", "<na>", "n/a", "\\n"})
FREE_TEXT = {"title", "original_title", "overview", "tagline"}
SIGNED_BIGINT_MAX = 2**63 - 1
OVERVIEW_BINS = (0, 29, 99, 249, 499, 999, 1999, 4999)
VOTES_BINS = (0, 9, 24, 49, 99, 199, 999, 9999)
RUNTIME_BINS = (0, 10, 29, 59, 89, 119, 179, 239)
BAD_UNICODE = re.compile(r"[\udc80-\udcff\ufffd]")
MOJIBAKE = re.compile(r"(?:Ã[\x80-\xbf]|Â[\x80-\xbf]|â€|ðŸ)")


def integer(value: str, minimum: int = 0) -> int | None:
    """Accept integer literals and integral decimal representations without float rounding."""
    found = re.fullmatch(r"\+?([0-9]{1,19})(?:\.0+)?", value.strip())
    if found is None:
        return None
    result = int(found[1])
    return result if minimum <= result <= SIGNED_BIGINT_MAX else None


def number(value: str, maximum: float = math.inf) -> float | None:
    try:
        result = float(value)
    except ValueError:
        return None
    return result if math.isfinite(result) and 0 <= result <= maximum else None


def imdb_id(value: str) -> str | None:
    normalized = value.strip().lower()
    return normalized if re.fullmatch(r"tt[0-9]{7,12}", normalized) and int(normalized[2:]) else None


def iso_date(value: str) -> date | None:
    text = value.strip()
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
        try:
            return date.fromisoformat(text)
        except ValueError:
            pass
    return None


def bucket(value: int, upper_bounds: tuple[int, ...]) -> str:
    lower = 0
    for upper in upper_bounds:
        if value <= upper:
            return str(upper) if upper == lower else f"{lower}–{upper}"
        lower = upper + 1
    return f"{lower}+"


def missing(field: str, value: str) -> bool:
    markers = {"", "<na>", "\\n"} if field in FREE_TEXT else PLACEHOLDERS
    return value.strip().casefold() in markers


def csv_batches(path: Path, batch_size: int = 12_000) -> Iterator[tuple[pd.DataFrame, list, list]]:
    """Return source strings and physical line numbers, including quoted multiline records."""
    with path.open(encoding="utf-8-sig", errors="surrogateescape", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        header = next(reader, [])
        if len(header) != len(set(header)) or not set(SOURCE_COLUMNS).issubset(header):
            raise ValueError(f"CSV header is missing fields or has duplicate names: {header}")
        while True:
            rows, lines, malformed = [], [], []
            for _ in range(batch_size):
                first_line = reader.line_num + 1
                try:
                    row = next(reader)
                except StopIteration:
                    break
                except csv.Error as error:
                    malformed.append((first_line, {}, str(error)))
                    continue
                if len(row) != len(header):
                    malformed.append((first_line, dict(zip(header, row)), f"{len(row)} columns"))
                    continue
                rows.append(row)
                lines.append(first_line)
            if not rows and not malformed:
                break
            # Arrow-backed string inference cannot represent undecodable bytes kept by surrogateescape.
            yield pd.DataFrame(rows, columns=header, dtype=object), lines, malformed


def sha256_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def row_fingerprint(values: tuple[str, ...]) -> bytes:
    return hashlib.blake2b(repr(values).encode("utf-8", "surrogatepass"), digest_size=16).digest()


def list_format(value: str) -> str:
    if value.lstrip().startswith(("[", "{", "(")):
        return "structured_or_bracketed"
    if "," in value:
        return "comma_delimited"
    if "|" in value or ";" in value:
        return "pipe_or_semicolon"
    return "single_value"


class SourceProfile:
    """Profile decoded source fields before applying any cleaning or exclusion rules."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.rows = self.malformed = self.exact = 0
        self.columns: list[str] = []
        self.missing: Counter = Counter()
        self.tmdb: Counter = Counter()
        self.imdb: Counter = Counter()
        self.hashes: set[bytes] = set()
        self.distributions = {field: Counter() for field in (
            "vote_average", "vote_count", "averageRating", "numVotes", "runtime", "release_year",
            "original_language", "genres", "overview_length", "status", "adult",
        )}
        self.invalid: Counter = Counter()
        self.encoding: Counter = Counter()
        self.list_formats = {field: Counter() for field in LIST_COLUMNS}
        self.list_examples: dict = {field: {} for field in LIST_COLUMNS}

    def observe(self, frame: pd.DataFrame, malformed_count: int) -> None:
        self.columns = list(frame.columns)
        self.rows += len(frame) + malformed_count
        self.malformed += malformed_count
        for field in self.columns:
            markers = {"", "<na>", "\\n"} if field in FREE_TEXT else PLACEHOLDERS
            stripped = frame[field].str.strip()
            absent = stripped.str.casefold().isin(markers)
            self.missing[field] += int(absent.sum())
            self.encoding[f"{field}:invalid_bytes_or_replacement"] += int(stripped.str.contains(BAD_UNICODE).sum())
            self.encoding[f"{field}:possible_mojibake"] += int(stripped.str.contains(MOJIBAKE).sum())

        for values in frame.itertuples(index=False, name=None):
            row = dict(zip(self.columns, values))
            digest = row_fingerprint(values)
            self.exact += digest in self.hashes
            self.hashes.add(digest)
            tmdb = integer(row["id"], 1)
            imdb = imdb_id(row["tconst"])
            if tmdb is not None:
                self.tmdb[tmdb] += 1
            else:
                self.invalid["id"] += not missing("id", row["id"])
            if imdb is not None:
                self.imdb[imdb] += 1
            else:
                self.invalid["tconst"] += not missing("tconst", row["tconst"])

            for field in ("vote_average", "averageRating"):
                value = number(row[field], 10)
                if value is not None:
                    self.distributions[field][f"{int(value)}"] += 1
                else:
                    self.invalid[field] += not missing(field, row[field])
            for field, boundaries in (("vote_count", VOTES_BINS), ("numVotes", VOTES_BINS), ("runtime", RUNTIME_BINS)):
                value = integer(row[field])
                if value is not None:
                    self.distributions[field][bucket(value, boundaries)] += 1
                    if field == "runtime" and value == 0:
                        self.invalid["runtime_zero"] += 1
                else:
                    self.invalid[field] += not missing(field, row[field])
            for field in ("budget", "revenue", "popularity"):
                parsed = number(row[field]) if field == "popularity" else integer(row[field])
                self.invalid[field] += parsed is None and not missing(field, row[field])
            release = iso_date(row["release_date"])
            if release:
                self.distributions["release_year"][str(release.year)] += 1
            else:
                self.invalid["release_date"] += not missing("release_date", row["release_date"])
            language = row["original_language"].strip().lower()
            self.invalid["original_language_syntax"] += (
                not missing("original_language", language) and not re.fullmatch(r"[a-z]{2,3}", language)
            )
            for field in ("original_language", "status", "adult"):
                if not missing(field, row[field]):
                    self.distributions[field][row[field].strip()] += 1
            self.invalid["adult"] += not missing("adult", row["adult"]) and row["adult"].strip().lower() not in {
                "true", "false", "1", "0", "yes", "no",
            }
            self.distributions["overview_length"][bucket(len(row["overview"].strip()), OVERVIEW_BINS)] += 1
            self.distributions["genres"].update(set(part.strip() for part in row["genres"].split(",") if part.strip()))
            for field in LIST_COLUMNS:
                if not missing(field, row[field]):
                    kind = list_format(row[field])
                    self.list_formats[field][kind] += 1
                    self.list_examples[field].setdefault(kind, row[field][:250])

    def result(self) -> dict:
        valid_rows = self.rows - self.malformed
        return {
            "filename": self.path.name, "size_bytes": self.path.stat().st_size,
            "rows": self.rows, "column_count": len(self.columns), "malformed_records": self.malformed,
            "source_type": "CSV strings; types inferred by column semantics, never by sample coercion",
            "logical_types": {name: (
                "integer" if name in {"id", "vote_count", "numVotes", "runtime", "budget", "revenue"}
                else "number" if name in {"vote_average", "averageRating", "popularity"}
                else "list encoded as text" if name in LIST_COLUMNS else "ISO date" if name == "release_date"
                else "boolean" if name == "adult" else "text"
            ) for name in self.columns},
            "missing": {name: {"count": self.missing[name], "percent": round(100 * self.missing[name] / max(valid_rows, 1), 4)}
                        for name in self.columns},
            "presence": {field: valid_rows - self.missing[field] for field in ("cast", "directors", "poster_path", "backdrop_path")},
            "duplicates": {"exact_extra_rows": self.exact, **{
                f"{kind}_{suffix}": sum((count - 1 if suffix == "extra_rows" else 1) for count in counts.values() if count > 1)
                for kind, counts in (("tmdb", self.tmdb), ("imdb", self.imdb)) for suffix in ("extra_rows", "groups")
            }},
            "invalid_nonmissing": dict(self.invalid), "encoding_indicators": {k: v for k, v in self.encoding.items() if v},
            "list_formats": self.list_formats, "list_examples": self.list_examples,
            "distributions": self.distributions,
        }


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    profile = SourceProfile(args.input)
    for frame, _, malformed in csv_batches(args.input):
        profile.observe(frame, len(malformed))
    result = profile.result()
    result["sha256"] = sha256_file(args.input)
    args.report.write_text(json.dumps(result, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
