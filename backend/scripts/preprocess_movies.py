"""Build the offline MovieMatch data products from the full TMDB + IMDb CSV."""

import argparse
import csv
import json
import logging
import os
import random
import tempfile
from collections import Counter
from contextlib import ExitStack, contextmanager, nullcontext
from datetime import date
from pathlib import Path

from app.nlp.artifacts import sha256
from scripts.movie_dataset_profile import LIST_COLUMNS, SourceProfile, csv_batches, row_fingerprint
from scripts.movie_dedup import Candidate, SourceIdentityAudit, deduplicate
from scripts.movie_images import IMAGE_REPORT_HEADER, ImageValidator
from scripts.movie_metadata import GENRES, clean_text, normalize
from scripts.movie_outputs import EXTENDED_FILES, OUTPUT_FILES, existing_ids, export_movies, json_text, write_json

VERSION = "1.3.0"
THRESHOLDS = (0, 10, 25, 50, 100, 200)
BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
DEMO = BACKEND / "app/data"
LOG = logging.getLogger("preprocess_movies")


def nonnegative(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("expected a nonnegative integer") from error
    if parsed < 0:
        raise argparse.ArgumentTypeError("expected a nonnegative integer")
    return parsed


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    source = REPO / "data/moviemovie-dataset.csv"
    parser.add_argument("--input", type=Path, default=source if source.is_file() else source.with_suffix(".csv.csv"))
    parser.add_argument("--output-dir", type=Path, default=REPO / "data/processed")
    parser.add_argument("--min-votes", type=nonnegative, default=10)
    parser.add_argument("--min-overview-length", type=nonnegative, default=30)
    parser.add_argument("--min-runtime", type=nonnegative)
    for name, default in (("require-cast", True), ("require-backdrop", False), ("require-directors", False), ("verify-images", True)):
        parser.add_argument(f"--{name}", action=argparse.BooleanOptionalAction, default=default)
    parser.add_argument("--max-movies", type=nonnegative)
    parser.add_argument("--include-adult", action="store_true")
    sample = parser.add_mutually_exclusive_group()
    sample.add_argument("--image-check-limit", type=nonnegative, default=100)
    sample.add_argument("--image-check-all", action="store_true")
    parser.add_argument("--image-cache", type=Path, help="path to the reusable SQLite cache")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--preview-size", type=nonnegative,
                        help="write preview.xlsx of this size; the extended export defaults to 1000 rows")
    parser.add_argument("--extended-export", action="store_true", help="also write the complete CSV and detailed diagnostics")
    parser.add_argument("--as-of-date", type=date.fromisoformat, default=date.today())
    parser.add_argument("--existing-catalog", action="append", type=Path, default=[],
                        help="offline Movie array or export_catalog snapshot for UUID reuse; repeatable")
    return parser.parse_args(argv)


@contextmanager
def staged_output(target: Path, *, omitted_files: frozenset[str]):
    """Publish only a finished run, preserving a prior output and rejecting unmanaged files."""
    target.parent.mkdir(parents=True, exist_ok=True)
    lock = target.parent / f".{target.name}.preprocessing.lock"
    handle = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    os.close(handle)
    try:
        if target.exists() and (not target.is_dir() or any(
            file.name not in OUTPUT_FILES or not file.is_file() or file.is_symlink() for file in target.iterdir()
        )):
            raise ValueError(f"Output directory contains files not managed by this pipeline: {target}")
        if any((target / name).exists() for name in omitted_files):
            raise ValueError(f"Existing detailed outputs in {target}; use --extended-export or a different --output-dir")
        with tempfile.TemporaryDirectory(prefix=f".{target.name}-", dir=target.parent) as staging:
            stage = Path(staging) / "result"
            backup = Path(staging) / "previous"
            stage.mkdir()
            yield stage
            if target.exists():
                target.rename(backup)
            try:
                stage.rename(target)
            except BaseException:
                if backup.exists():
                    backup.rename(target)
                raise
    finally:
        lock.unlink(missing_ok=True)


class Rejections:
    def __init__(self, stream) -> None:
        self.primary: Counter = Counter()
        self.additional: Counter = Counter()
        self.writer = csv.writer(stream) if stream is not None else None
        if self.writer is not None:
            self.writer.writerow(("source_row", "tmdb_id", "imdb_id", "title", "primary_reason", "additional_reasons",
                                  "selected_source_row", "detail"))

    def add(self, row: dict, reasons: list[str], *, winner: int | None = None, detail: str = "") -> None:
        primary, *additional = reasons
        self.primary[primary] += 1
        self.additional.update(additional)
        if self.writer is not None:
            self.writer.writerow((row["source_row"], row.get("tmdb_id"), row.get("imdb_id"), row.get("title"),
                                  primary, json_text(additional), winner, detail))


def source_pass(args: argparse.Namespace, profile: SourceProfile, rejected: Rejections, review_stream):
    potential: list[Candidate] = []
    review_counts: Counter = Counter()
    detected: Counter = Counter()
    identity_audit = SourceIdentityAudit()
    options = dict(min_length=args.min_overview_length, min_runtime=args.min_runtime, require_cast=args.require_cast,
                   require_backdrop=args.require_backdrop, require_directors=args.require_directors, include_adult=args.include_adult)
    for frame, source_lines, malformed in csv_batches(args.input):
        profile.observe(frame, len(malformed))
        for line, partial, detail in malformed:
            rejected.add({"source_row": line, "tmdb_id": clean_text(partial.get("id", "")),
                          "imdb_id": clean_text(partial.get("tconst", "")), "title": clean_text(partial.get("title", ""))},
                         ["malformed_csv_record"], detail=detail)
        for line, values in zip(source_lines, frame.itertuples(index=False, name=None), strict=True):
            source = dict(zip(profile.columns, values))
            movie, problems, corrections, review = normalize(source, line, args.as_of_date, **options)
            identity_audit.observe(movie["tmdb_id"], movie["imdb_id"], line)
            for field in LIST_COLUMNS:
                detected[f"empty_{field}_after_cleaning"] += not movie[field]
            detected["missing_overview_after_cleaning"] += not movie["overview"]
            detected["missing_or_invalid_poster"] += not movie["poster_url"]
            detected["adult_true"] += movie["adult"] is True
            votes = movie["tmdb_vote_count"]
            below = votes is not None and votes < args.min_votes
            detected["tmdb_votes_below_10"] += votes is not None and votes < 10
            detected["unreleased_or_cancelled"] += "unreleased" in problems or "cancelled" in problems
            if review:
                review_counts.update(review.keys())
                if review_stream is not None:
                    review_stream.write(json_text({"source_row": line, "tmdb_id": movie["tmdb_id"], **review}) + "\n")
            if problems or below:
                reasons = problems + (["tmdb_votes_below_minimum"] if below else [])
                for source_name, target in (("id", "tmdb_id"), ("tconst", "imdb_id"), ("title", "title")):
                    if movie[target] is None:
                        movie[target] = clean_text(source[source_name]) or None
                rejected.add(movie, reasons)
            if not problems:
                potential.append(Candidate(movie, row_fingerprint(values), dict(corrections)))
        LOG.info("Read %s source records; %s pass the non-vote filters", profile.rows, len(potential))
    return potential, detected, review_counts, list(identity_audit.records())


def check_images(args: argparse.Namespace, directory: Path, candidates: list[Candidate], local_winners: list[Candidate]) -> dict:
    if not args.verify_images:
        cohort = []
    elif args.image_check_all:
        cohort = candidates
    else:
        cohort = random.Random(args.seed).sample(sorted(local_winners, key=lambda entry: entry.movie["tmdb_id"]),
                                                min(args.image_check_limit, len(local_winners)))
    report = (directory / "image_validation_report.csv").open("w", encoding="utf-8", newline="") if args.extended_export else nullcontext()
    with report as stream:
        if not cohort:
            if stream is not None:
                csv.writer(stream).writerow(IMAGE_REPORT_HEADER)
            return {"films_selected": 0, "unique_urls": {}, "actual_http_requests": 0, "unique_urls_checked_live": 0,
                    "unique_urls_from_cache": 0, "temporary_errors": 0, "verified_urls": [], "api_key_available": bool(os.environ.get("TMDB_API_KEY"))}
        cache = args.image_cache or args.output_dir.parent / f".{args.output_dir.name}-image-cache.sqlite3"
        cache.parent.mkdir(parents=True, exist_ok=True)
        LOG.info("Checking image URLs for %s records", len(cohort))
        with ImageValidator(cache, stream) as validator:
            validator.validate(cohort, args.require_backdrop)
            stats = Counter(result.status for result in validator.results.values())
            return {
                "films_selected": len(cohort), "unique_urls": stats,
                "actual_http_requests": sum(result.requests for result in validator.results.values()),
                "unique_urls_checked_live": sum(result.requests > 0 for result in validator.results.values()),
                "unique_urls_from_cache": sum(result.cached for result in validator.results.values()),
                "temporary_errors": sum(stats[key] for key in ("timeout", "server_error", "network_error", "rate_limited")),
                "verified_urls": {url for url, result in validator.results.items() if result.status == "available"},
                "api_key_available": bool(validator.api_key),
            }


def write_report(directory: Path, report: dict) -> None:
    path = directory / "preprocessing_report.json"
    sizes = {file.name: file.stat().st_size for file in directory.iterdir()}
    sizes[path.name] = 0
    report["output_sizes_bytes"] = sizes
    for _ in range(10):
        write_json(path, report)
        measured = path.stat().st_size
        if sizes[path.name] == measured:
            return
        sizes[path.name] = measured
    raise RuntimeError("Report size did not stabilize")


def preprocess(args: argparse.Namespace) -> dict:
    """Run the full preprocessing and publish outputs only after contract validation and reconciliation."""
    args.input = args.input.resolve(strict=True)
    args.output_dir = args.output_dir.resolve()
    if args.input.is_relative_to(args.output_dir) or DEMO.resolve().is_relative_to(args.output_dir) or args.output_dir.is_relative_to(DEMO.resolve()):
        raise ValueError("The output directory must not replace the source or the demonstration catalog")
    if args.image_cache and args.image_cache.resolve().is_relative_to(args.output_dir):
        raise ValueError("The reusable image cache must be outside the managed output directory")
    source_digest = sha256(args.input)
    known_ids = existing_ids([DEMO / "movies.json", *args.existing_catalog])
    genre_names = {slug: name for slug, name in GENRES.values()}
    genre_names.update((entry["slug"], entry["name"]) for entry in json.loads((DEMO / "genres.json").read_bytes()))
    preview_size = args.preview_size
    if args.extended_export and preview_size is None:
        preview_size = 1_000
    omitted_files = frozenset() if args.extended_export else EXTENDED_FILES
    if preview_size is not None:
        omitted_files -= {"preview.xlsx"}
    with staged_output(args.output_dir, omitted_files=omitted_files) as directory:
        profile = SourceProfile(args.input)
        with ExitStack() as stack:
            rejection_stream = review_stream = None
            if args.extended_export:
                rejection_stream = stack.enter_context((directory / "rejected_movies.csv").open("w", encoding="utf-8-sig", newline=""))
                review_stream = stack.enter_context((directory / "metadata_review.jsonl").open("w", encoding="utf-8", newline="\n"))
            rejected = Rejections(rejection_stream)
            possible, detected, metadata_review, source_conflicts = source_pass(args, profile, rejected, review_stream)
            source = profile.result()
            source["sha256"] = source_digest
            del profile
            if args.extended_export:
                write_json(directory / "source_profile.json", source)
            sensitivity = {str(threshold): len(deduplicate(
                candidate for candidate in possible if candidate.movie["cast"] and candidate.movie["tmdb_vote_count"] >= threshold
            )[0]) for threshold in THRESHOLDS}
            eligible = [candidate for candidate in possible if candidate.movie["tmdb_vote_count"] >= args.min_votes]
            del possible
            local = deduplicate(eligible)[0] if args.verify_images and not args.image_check_all and args.image_check_limit else []
            images = check_images(args, directory, eligible, local)
            for candidate in eligible:
                if candidate.image_exclusion:
                    rejected.add(candidate.movie, [candidate.image_exclusion])
            winners, discarded, conflicts = deduplicate((entry for entry in eligible if not entry.image_exclusion), audit=True)
            for candidate, reason, winner in discarded:
                rejected.add(candidate.movie, [reason], winner=winner)
            if args.max_movies is not None:
                winners.sort(key=lambda entry: (-entry.movie["tmdb_vote_count"], entry.movie["tmdb_id"]))
                for candidate in winners[args.max_movies:]:
                    rejected.add(candidate.movie, ["max_movies_limit"])
                winners = winners[:args.max_movies]
        if args.extended_export:
            with (directory / "external_id_conflicts.jsonl").open("w", encoding="utf-8", newline="\n") as stream:
                for conflict in [*source_conflicts, *conflicts]:
                    stream.write(json_text(conflict) + "\n")

        if len(winners) + sum(rejected.primary.values()) != source["rows"]:
            raise RuntimeError("Source record count does not reconcile with retained and rejected records")
        checked = images.pop("verified_urls")
        post_count = sum(bool(candidate.movie["poster_url"]) for candidate in winners)
        backdrop_count = sum(bool(candidate.movie["backdrop_url"]) for candidate in winners)
        images.update(posters=post_count, backdrops=backdrop_count, movies_without_backdrop=len(winners) - backdrop_count,
                      unconfirmed_output_references=sum(bool(url) and url not in checked for entry in winners
                                                       for url in (entry.movie["poster_url"], entry.movie["backdrop_url"])))
        corrected: Counter = Counter()
        for candidate in winners:
            corrected.update(candidate.corrections)
            for slug, name in zip(candidate.movie["genres"], candidate.movie["genre_names"], strict=True):
                genre_names.setdefault(slug, name[:100])
        LOG.info("Writing and validating %s retained movies", len(winners))
        output = export_movies(directory, winners, known_ids, preview_size, args.seed, genre_names,
                               extended_export=args.extended_export)
        if sha256(args.input) != source_digest:
            raise RuntimeError("Source CSV changed during processing; results not published")
        report = {
            "version": VERSION, "source": source, "output": output,
            "parameters": {key: str(value) if isinstance(value, (Path, date)) else [str(item) for item in value]
                           if isinstance(value, list) else value for key, value in vars(args).items()},
            "retained_rows": len(winners), "retained_unique_tmdb_ids": len({entry.movie["tmdb_id"] for entry in winners}),
            "retained_percent": round(100 * len(winners) / max(source["rows"], 1), 4),
            "rejected_rows": sum(rejected.primary.values()), "rejections_primary": rejected.primary,
            "rejections_additional": rejected.additional, "detected_source_conditions": detected,
            "removed_duplicates": sum(count for key, count in rejected.primary.items() if key.startswith("duplicate_")),
            "identity_conflict_groups": len(conflicts), "source_id_conflict_groups": len(source_conflicts),
            "source_id_conflicts_by_type": Counter(entry["reason"] for entry in source_conflicts), "metadata_review": metadata_review,
            "retained_rows_with_corrections": sum(bool(entry.corrections) for entry in winners), "corrections": corrected,
            "vote_threshold_sensitivity": sensitivity, "images": images,
        }
        write_report(directory, report)
    LOG.info("Finished: %s retained, %s rejected", report["retained_rows"], report["rejected_rows"])
    return report


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # Request URLs may include the local TMDB API key.
    parser_args = parse_args()
    try:
        preprocess(parser_args)
    except (OSError, ValueError, RuntimeError) as error:
        LOG.error("%s", error)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
