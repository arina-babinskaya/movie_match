"""Build, resume or check a local E5 index using the prepared Parquet catalog."""

import argparse
import json
from dataclasses import dataclass
from hashlib import sha256 as new_digest
from pathlib import Path
from time import perf_counter
from uuid import UUID

import numpy as np
from pyarrow.parquet import ParquetFile
from pydantic import ValidationError

from app.catalog.parquet import CATALOG_FILE, MOVIE_COLUMNS, PROCESSED, movie_from_row
from app.config import E5_INDEX_DIR, E5_MODEL, E5_REVISION
from app.nlp.artifacts import lock_output, sha256, write_json
from app.nlp.transformer import BATCH_SIZE, EMBEDDING_DIM, MAX_SEQ_LENGTH, TransformerEncoder
from app.search.engine import CatalogSnapshot, snapshot_from_movies
from app.search.semantic import FORMAT_VERSION, IDS, INDEX_FILES, MANIFEST, MATRIX, TEXT_VERSION, load_index, validate_vectors

DEFAULT_SOURCE = PROCESSED / CATALOG_FILE
TEXT_FIELDS = ("title", "overview", "original_title", "genre_names", "keywords", "tagline", "directors", "cast")


@dataclass(frozen=True)
class BuildOptions:
    source: Path = DEFAULT_SOURCE
    output: Path = E5_INDEX_DIR
    model_name: str = E5_MODEL
    model_revision: str = E5_REVISION
    device: str = "auto"
    batch_size: int = BATCH_SIZE
    max_seq_length: int = MAX_SEQ_LENGTH
    limit: int | None = None
    resume: bool = False
    force: bool = False
    download: bool = False


def format_movie_text(row: dict) -> str:
    lines = [str(row["title"]).strip()]
    if row.get("overview"):
        lines.append(" ".join(row["overview"].split()))
    if row.get("original_title") and row["original_title"] != row["title"]:
        lines.append(f"Original title: {row['original_title']}")
    if row.get("tagline"):
        lines.append(f"Tagline: {row['tagline'][:280]}")
    for key, label, limit in (("genre_names", "Genres", 10), ("keywords", "Themes", 12),
                              ("directors", "Directors", 3), ("cast", "Cast", 5)):
        values = list(dict.fromkeys(row.get(key) or ()))[:limit]
        if values:
            lines.append(f"{label}: {', '.join(values)}")
    return "\n".join(lines)


def read_corpus(source: Path, limit: int | None = None) -> tuple[CatalogSnapshot, dict[UUID, str], int]:
    parquet = ParquetFile(source)
    total = parquet.metadata.num_rows
    count = min(total, limit) if limit is not None else total
    if count < 1:
        raise ValueError("The prepared catalog has no selected films")
    documents = {}
    movies = []
    external_ids = set()
    conflicts = 0
    for batch in parquet.iter_batches(columns=sorted(set(MOVIE_COLUMNS) | set(TEXT_FIELDS)), batch_size=1024):
        for row in batch.to_pylist():
            try:
                movie = movie_from_row(row)
            except ValidationError:
                conflicts += 1
                continue
            movie.genres.sort()
            if movie.id in documents or movie.external_id in external_ids:
                raise ValueError(f"Duplicate movie identifier in Parquet: {movie.external_id}")
            external_ids.add(movie.external_id)
            documents[movie.id] = format_movie_text(row)
            movies.append(movie)
            if len(movies) == count:
                break
        if len(movies) == count:
            break
    if not movies:
        raise ValueError("The Parquet catalog has no rows compatible with the Movie contract")
    if conflicts:
        print(f"Skipped {conflicts:,} rows incompatible with the Movie contract", flush=True)
    return snapshot_from_movies(sorted(movies, key=lambda movie: movie.id)), documents, len(movies) if limit is None else total


def model_options(options: BuildOptions) -> dict:
    return dict(model_name=options.model_name, model_revision=options.model_revision, max_seq_length=options.max_seq_length)


def check_managed(directory: Path) -> None:
    if not directory.exists():
        return
    if directory.is_symlink() or not directory.is_dir() or any(
        entry.name not in INDEX_FILES or not entry.is_file() or entry.is_symlink() for entry in directory.iterdir()
    ):
        raise ValueError(f"Index directory contains unrelated files: {directory}")


def remove_index_directory(directory: Path) -> None:
    check_managed(directory)
    if directory.exists():
        for entry in directory.iterdir():
            entry.unlink()
        directory.rmdir()


def publish_index(candidate: Path, output: Path, previous: Path) -> None:
    if output.exists():
        output.replace(previous)
    try:
        candidate.replace(output)
    except BaseException:
        if previous.exists():
            previous.replace(output)
        raise
    remove_index_directory(previous)


def build_index(options: BuildOptions, *, encoder_factory=TransformerEncoder) -> None:
    import importlib.metadata as metadata

    import psutil
    import torch

    started = perf_counter()
    source = options.source.resolve(strict=True)
    output = options.output.resolve()
    if options.output.is_symlink() or source.is_relative_to(output):
        raise ValueError("The index directory must not contain the source catalog")
    if options.limit is not None and output == E5_INDEX_DIR.resolve():
        raise ValueError("--limit-movies requires a separate --output-dir for the smoke index")
    if options.resume and options.force:
        raise ValueError("Choose --resume or --force")
    stage = output.with_name(f".{output.name}.build")
    if stage.is_symlink() or source.is_relative_to(stage):
        raise ValueError("Unsafe index staging directory")
    candidate, previous, journal = stage / "candidate", stage / "previous", stage / "progress.json"

    with lock_output(stage):
        check_managed(previous)
        if previous.exists() and not output.exists():
            previous.replace(output)
        check_managed(output)
        if options.limit is not None and output.exists():
            existing_manifest = output / MANIFEST
            if not existing_manifest.is_file() or json.loads(existing_manifest.read_bytes())["indexed_all_movies"]:
                raise ValueError("A smoke index cannot replace a full index or an unverified directory")
        if previous.exists():
            remove_index_directory(previous)
        if output.exists() and not (options.force or options.resume):
            raise ValueError("A published index exists. Use --check, or --force to replace it after validation.")
        if candidate.exists() and not (options.resume or options.force):
            raise ValueError("An unfinished build exists. Use --resume or --force.")
        if options.resume and not (candidate.is_dir() and journal.is_file()):
            raise ValueError("No unfinished build is available to resume")
        check_managed(candidate)

        source_sha = sha256(source)
        snapshot, docs, total = read_corpus(source, options.limit)
        ids = sorted(docs, key=lambda movie_id: (len(docs[movie_id]), movie_id))
        size = len(ids)
        encoder = encoder_factory(**model_options(options), device=options.device, batch_size=options.batch_size,
                                  local_files_only=not options.download)
        cuda = encoder.device == "cuda"
        if cuda:
            torch.cuda.reset_peak_memory_stats()
        libraries = {name: metadata.version(name) for name in (
            "torch", "sentence-transformers", "transformers", "huggingface-hub", "tokenizers", "safetensors", "numpy", "pyarrow",
        )}
        settings = dict(
            **model_options(options), format_version=FORMAT_VERSION, text_format_version=TEXT_VERSION,
            text_fields=list(TEXT_FIELDS), shape=[size, EMBEDDING_DIM], dtype="float32", catalog_revision=snapshot.revision,
            source_sha256=source_sha, indexed_all_movies=options.limit is None, source_movies=total,
            device=encoder.device, precision=encoder.precision, batch_size=options.batch_size, libraries=libraries,
        )
        digest = new_digest()
        process = psutil.Process()
        memory = process.memory_info()
        peak_ram = getattr(memory, "peak_wset", memory.rss)
        peak_cuda = 0
        peak_reserved = 0
        previous_elapsed = 0.0
        done = 0
        if options.resume:
            progress = json.loads(journal.read_bytes())
            if progress["settings"] != settings or json.loads((candidate / IDS).read_bytes()) != list(map(str, ids)):
                raise ValueError("Cannot resume with a different catalog, model, software or indexing configuration")
            matrix = np.load(candidate / MATRIX, mmap_mode="r+", allow_pickle=False)
            if not isinstance(matrix, np.memmap) or matrix.shape != (size, EMBEDDING_DIM) or matrix.dtype != np.float32:
                raise ValueError("Invalid unfinished matrix")
            done = progress["done"]
            if type(done) is not int or not 0 <= done <= size:
                raise ValueError("Invalid progress row count")
            validate_vectors(matrix[:done], done)
            digest.update(memoryview(matrix[:done]).cast("B"))
            if digest.hexdigest() != progress["prefix_sha256"]:
                raise ValueError("Unfinished matrix checksum mismatch")
            previous_elapsed = progress["elapsed_seconds"]
            peak_ram = max(peak_ram, progress["peak_ram_bytes"])
            peak_cuda = progress["peak_cuda_allocated_bytes"]
            peak_reserved = progress["peak_cuda_reserved_bytes"]
            batch_size = progress["effective_batch_size"]
            if type(batch_size) is not int or not 1 <= batch_size <= options.batch_size:
                raise ValueError("Invalid saved batch size")
            encoder.batch_size = batch_size
        else:
            remove_index_directory(candidate)
            journal.unlink(missing_ok=True)
            candidate.mkdir()
            write_json(candidate / IDS, list(map(str, ids)))
            matrix = np.lib.format.open_memmap(candidate / MATRIX, mode="w+", dtype=np.float32, shape=(size, EMBEDDING_DIM))
            batch_size = options.batch_size

        def checkpoint(data: np.memmap) -> None:
            nonlocal peak_ram, peak_cuda, peak_reserved
            memory = process.memory_info()
            peak_ram = max(peak_ram, getattr(memory, "peak_wset", memory.rss))
            peak_cuda = max(peak_cuda, torch.cuda.max_memory_allocated() if cuda else 0)
            peak_reserved = max(peak_reserved, torch.cuda.max_memory_reserved() if cuda else 0)
            data.flush()
            write_json(journal, dict(settings=settings, done=done, prefix_sha256=digest.hexdigest(),
                                     effective_batch_size=batch_size, elapsed_seconds=previous_elapsed + perf_counter() - started,
                                     peak_ram_bytes=peak_ram, peak_cuda_allocated_bytes=peak_cuda,
                                     peak_cuda_reserved_bytes=peak_reserved))

        print(f"E5 {done:,}/{size:,} films, {encoder.device}, {encoder.precision}, batch {batch_size}", flush=True)
        checkpoint(matrix)
        begin, last = done, perf_counter()
        try:
            while done < size:
                end = min(done + batch_size, size)
                try:
                    vectors = encoder.encode_documents([docs[movie_id] for movie_id in ids[done:end]])
                except torch.cuda.OutOfMemoryError:
                    if not cuda or batch_size == 1:
                        raise
                else:
                    validate_vectors(vectors, end - done)
                    matrix[done:end] = vectors
                    digest.update(memoryview(matrix[done:end]).cast("B"))
                    done = end
                    checkpoint(matrix)
                    now = perf_counter()
                    if done == size or now - last >= 5:
                        elapsed = now - started
                        speed = (done - begin) / max(elapsed, 0.001)
                        eta = (size - done) / speed
                        print(f"{done:,}/{size:,} ({done / size:.1%}), {speed:.1f} films/s, "
                              f"{previous_elapsed + elapsed:.1f}s elapsed, ETA {eta:.1f}s, "
                              f"peak CUDA allocated {peak_cuda / 2**20:.0f} MiB", flush=True)
                        last = now
                    continue
                # The exception and its traceback are gone before clearing CUDA's cache.
                torch.cuda.empty_cache()
                batch_size = max(1, batch_size // 2)
                encoder.batch_size = batch_size
                checkpoint(matrix)
                print(f"CUDA ran out of memory. Retrying the uncommitted batch at size {batch_size}", flush=True)
        finally:
            del matrix

        if sha256(source) != source_sha:
            raise ValueError("Source catalog changed while indexing")
        write_json(candidate / MANIFEST, dict(
            settings, complete=True, hashes={name: sha256(candidate / name) for name in (MATRIX, IDS)},
            elapsed_seconds=previous_elapsed + perf_counter() - started, peak_ram_bytes=peak_ram,
            peak_cuda_allocated_bytes=peak_cuda, peak_cuda_reserved_bytes=peak_reserved, effective_batch_size=batch_size,
        ))
        load_index(candidate, snapshot, **model_options(options), allow_partial=options.limit is not None)
        publish_index(candidate, output, previous)
        journal.unlink()
        print(f"Published {size:,} × {EMBEDDING_DIM} float32 vectors at {output}; "
              f"peak RAM {peak_ram / 2**20:.0f} MiB, CUDA allocated {peak_cuda / 2**20:.0f} MiB", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", dest="source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--output-dir", dest="output", type=Path, default=E5_INDEX_DIR)
    parser.add_argument("--model-name", default=E5_MODEL)
    parser.add_argument("--model-revision", default=E5_REVISION)
    parser.add_argument("--device", choices=("auto", "cpu", "cuda"), default="auto")
    parser.add_argument("--batch-size", type=int, default=BATCH_SIZE)
    parser.add_argument("--max-seq-length", type=int, default=MAX_SEQ_LENGTH)
    parser.add_argument("--limit-movies", dest="limit", type=int)
    parser.add_argument("--download-model", dest="download", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--resume", action="store_true")
    mode.add_argument("--force", action="store_true")
    mode.add_argument("--check", action="store_true", help="validate published artifacts without loading E5")
    args = vars(parser.parse_args())
    check = args.pop("check")
    options = BuildOptions(**args)
    try:
        if check:
            snapshot, _, _ = read_corpus(options.source, options.limit)
            manifest, _, _ = load_index(options.output, snapshot, **model_options(options), allow_partial=options.limit is not None)
            if manifest.source_sha256 != sha256(options.source):
                raise ValueError("Source file checksum differs from the index")
            print(f"Index check passed: {manifest.shape[0]:,} films, catalog revision {manifest.catalog_revision}")
        else:
            build_index(options)
    except (OSError, ValueError, RuntimeError, ImportError, KeyError, TypeError) as error:
        parser.exit(1, f"E5 indexing failed: {error}\n")


if __name__ == "__main__":
    main()
