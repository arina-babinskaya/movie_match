"""Build word IDs and complete token sequences from a verified MovieMatch JSONL corpus."""

import argparse
import json
import logging
import platform
import tempfile
import unicodedata
from collections import Counter
from collections.abc import Iterator
from itertools import islice
from pathlib import Path
from uuid import UUID

import pyarrow as pa
import pyarrow.parquet as pq

from app.nlp.artifacts import lock_output, sha256, write_json
from app.nlp.tokenizer import REGULAR_START, UNK_ID, VOCABULARY_FILE, TokenizerConfig, WordTokenizer, words

REPO = Path(__file__).resolve().parents[2]
DEFAULT_INPUT = REPO / "data/processed/movies_nlp.jsonl"
DEFAULT_OUTPUT = REPO / "data/nlp"
PARQUET_FILE = "tokenized_movies.parquet"
REPORT_FILE = "tokenization_report.json"
TEXT_FIELDS = ("nlp_text", "nlp_plot_text", "nlp_metadata_text")
ROW_GROUP_SIZE = 1024
OOV_REVIEW_THRESHOLD = 0.05
LOG = logging.getLogger(__name__)

SCHEMA = pa.schema([
    ("id", pa.string()), ("external_id", pa.string()), ("title", pa.string()),
    ("token_ids", pa.list_(pa.int32())), ("token_count", pa.int32()),
])


def input_rows(path: Path, text_field: str, limit_movies: int | None) -> Iterator[tuple[str, str, str, str]]:
    """Reject malformed corpus rows instead of silently changing the catalog."""
    with path.open(encoding="utf-8-sig") as stream:
        for line_no, line in enumerate(islice(stream, limit_movies), 1):
            try:
                row = json.loads(line)
                identifier, external, title, text = (row[key] for key in ("id", "external_id", "title", text_field))
                if any(not isinstance(value, str) or not value.strip() for value in (identifier, external, title, text)):
                    raise ValueError("fields must be nonempty strings")
                UUID(identifier)
            except (ValueError, KeyError, TypeError) as error:
                raise ValueError(f"Invalid corpus row {line_no} in {path}: {error}") from error
            yield identifier, external, title, text


def prepare(path: Path, output: Path, *, text_field: str = "nlp_text", config: TokenizerConfig = TokenizerConfig(),
            limit_movies: int | None = None) -> dict:
    """Count all corpus words, then stream variable-length token sequences to Parquet."""
    if text_field not in TEXT_FIELDS or (limit_movies is not None and limit_movies < 1):
        raise ValueError("Choose a known text field and a positive --limit-movies")
    with lock_output(output):
        if any((output / name).exists() for name in (REPORT_FILE, "checkpoint.pt", "embeddings.pt")):
            raise ValueError(f"An NLP dataset or training run already exists in {output}; choose a new output directory")
        source_hash = sha256(path)
        counts: Counter[str] = Counter()
        movie_ids, external_ids = set(), set()
        for index, (identifier, external, _, text) in enumerate(input_rows(path, text_field, limit_movies), 1):
            movie_uuid = UUID(identifier)
            if movie_uuid in movie_ids or external in external_ids:
                raise ValueError(f"Duplicate movie identifiers at row {index}: {identifier} / {external}")
            movie_ids.add(movie_uuid)
            external_ids.add(external)
            counts.update(words(text, lowercase=config.lowercase))
            if index % 10_000 == 0:
                LOG.info("Counted tokens in %s films", f"{index:,}")
        if not counts:
            raise ValueError("Input contains no usable text tokens")

        tokenizer = WordTokenizer.from_counts(counts, config)
        ranked_top = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:25]
        lexical_total = sum(counts.values())
        unique_before = len(counts)
        del counts
        unknown = encoded_total = films = 0
        with tempfile.TemporaryDirectory(prefix=".prepare-", dir=output) as stage_name:
            stage = Path(stage_name)
            tokenizer.save(stage / VOCABULARY_FILE)
            with pq.ParquetWriter(stage / PARQUET_FILE, SCHEMA, compression="zstd") as writer:
                batch = []
                for identifier, external, title, text in input_rows(path, text_field, limit_movies):
                    ids = tokenizer.encode(text)
                    batch.append({"id": identifier, "external_id": external, "title": title,
                                  "token_ids": ids, "token_count": len(ids)})
                    unknown += ids.count(UNK_ID)
                    encoded_total += len(ids)
                    films += 1
                    if len(batch) == ROW_GROUP_SIZE:
                        writer.write_table(pa.Table.from_pylist(batch, schema=SCHEMA))
                        batch.clear()
                    if films % 10_000 == 0:
                        LOG.info("Encoded %s films", f"{films:,}")
                if batch:
                    writer.write_table(pa.Table.from_pylist(batch, schema=SCHEMA))
            if (sha256(path) != source_hash or films != len(movie_ids) or encoded_total != lexical_total + 2 * films
                    or unknown != lexical_total - sum(tokenizer.frequencies)):
                raise ValueError("Corpus content or encoding counts changed between passes")

            report = {
                "version": 1, "source": str(path.resolve()), "source_sha256": source_hash, "text_field": text_field,
                "limit_movies": limit_movies, "films": films, "lexical_tokens": lexical_total,
                "encoded_tokens_including_boundaries": encoded_total, "unique_lexical_tokens_before_filter": unique_before,
                "vocabulary_size": len(tokenizer), "vocabulary_lexical_tokens": len(tokenizer) - REGULAR_START,
                "unknown_tokens": unknown, "unknown_fraction": unknown / lexical_total,
                "unknown_review_threshold": OOV_REVIEW_THRESHOLD,
                "unknown_review_needed": unknown / lexical_total >= OOV_REVIEW_THRESHOLD,
                "most_frequent_tokens": [{"token": tok, "frequency": freq} for tok, freq in ranked_top],
                "python": platform.python_version(), "unicode": unicodedata.unidata_version,
                "files": {name: {"bytes": (stage / name).stat().st_size, "sha256": sha256(stage / name)}
                          for name in (VOCABULARY_FILE, PARQUET_FILE)},
            }
            write_json(stage / REPORT_FILE, report)
            for name in (VOCABULARY_FILE, PARQUET_FILE, REPORT_FILE):
                (stage / name).replace(output / name)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--text-field", choices=TEXT_FIELDS, default="nlp_text")
    parser.add_argument("--min-freq", type=int, default=5)
    parser.add_argument("--max-vocab-size", type=int, default=50_000)
    parser.add_argument("--preserve-case", action="store_true")
    parser.add_argument("--limit-movies", type=int, help="explicit small smoke dataset; omitted by default")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    try:
        config = TokenizerConfig(not args.preserve_case, args.min_freq, args.max_vocab_size)
        result = prepare(args.input, args.output_dir, text_field=args.text_field, config=config, limit_movies=args.limit_movies)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    LOG.info("%s films | %s words | %s vocabulary rows | %.2f%% UNK", f"{result['films']:,}",
             f"{result['lexical_tokens']:,}", f"{result['vocabulary_size']:,}", 100 * result["unknown_fraction"])


if __name__ == "__main__":
    main()
