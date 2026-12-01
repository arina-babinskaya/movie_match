"""Validated NumPy index and exact cosine search behind the existing SearchEngine port."""

import re
from pathlib import Path
from threading import Lock
from uuid import UUID

import numpy as np
from pydantic import BaseModel, Field, TypeAdapter

from app.config import DEFAULT_SEMANTIC_MIN_SIMILARITY, DEFAULT_SEMANTIC_SCORE_MARGIN, Settings
from app.contracts import SearchFilters, SearchRequest, SearchResult
from app.nlp.artifacts import sha256
from app.nlp.transformer import EMBEDDING_DIM, TransformerEncoder
from app.search.engine import CatalogSnapshot, SearchUnavailable, matches_filters

MATRIX = "movie_embeddings.npy"
IDS = "movie_ids.json"
MANIFEST = "index_manifest.json"
INDEX_FILES = frozenset({MATRIX, IDS, MANIFEST})
FORMAT_VERSION = 1
TEXT_VERSION = 1
ID_LIST = TypeAdapter(list[UUID])
KEYBOARD_ROWS = ("qwertyuiop", "asdfghjkl", "zxcvbnm")


def is_keyboard_noise(query: str) -> bool:
    words = re.findall(r"[^\W_]+", query.casefold())
    return not words or (len(words) >= 2 and all(
        len(word) >= 5 and any(word in row or word[::-1] in row for row in KEYBOARD_ROWS) for word in words
    ))


def relevance_threshold(scores: np.ndarray, minimum: float, margin: float) -> float:
    return max(minimum, float(scores.max()) - margin) if scores.size else minimum


class IndexManifest(BaseModel):
    format_version: int
    text_format_version: int
    text_fields: list[str]
    model_name: str
    model_revision: str
    max_seq_length: int
    shape: tuple[int, int]
    dtype: str
    catalog_revision: str
    source_sha256: str
    complete: bool
    indexed_all_movies: bool
    source_movies: int = Field(ge=1)
    device: str
    precision: str
    batch_size: int = Field(ge=1)
    elapsed_seconds: float = Field(ge=0)
    peak_ram_bytes: int = Field(ge=0)
    peak_cuda_allocated_bytes: int = Field(ge=0)
    peak_cuda_reserved_bytes: int = Field(ge=0)
    libraries: dict[str, str]
    hashes: dict[str, str]


def validate_vectors(matrix: np.ndarray, size: int) -> None:
    if not isinstance(matrix, np.ndarray) or matrix.shape != (size, EMBEDDING_DIM) or matrix.dtype != np.float32:
        raise ValueError(f"Expected float32 vectors of shape ({size}, {EMBEDDING_DIM})")
    for start in range(0, size, 2048):
        rows = matrix[start:start + 2048]
        if not np.isfinite(rows).all() or not np.allclose(np.linalg.norm(rows, axis=1), 1, atol=2e-4, rtol=0):
            raise ValueError("The index contains non-finite, zero or non-normalized vectors")


def load_index(
    directory: Path, snapshot: CatalogSnapshot, *, model_name: str, model_revision: str,
    max_seq_length: int, allow_partial: bool = False,
) -> tuple[IndexManifest, list[UUID], np.ndarray]:
    manifest = IndexManifest.model_validate_json((directory / MANIFEST).read_bytes())
    size = len(snapshot.movies)
    if not manifest.complete or (not allow_partial and not manifest.indexed_all_movies):
        raise ValueError("The index is unfinished or was built with --limit-movies")
    if (manifest.format_version, manifest.text_format_version, manifest.model_name, manifest.model_revision,
        manifest.max_seq_length) != (FORMAT_VERSION, TEXT_VERSION, model_name, model_revision, max_seq_length):
        raise ValueError("The model, text format or sequence length differs from the index")
    if manifest.catalog_revision != snapshot.revision:
        raise ValueError("The index belongs to a different catalog revision")
    if (manifest.shape != (size, EMBEDDING_DIM) or manifest.dtype != "float32" or not size
            or manifest.source_movies < size or (manifest.indexed_all_movies and manifest.source_movies != size)):
        raise ValueError("The index dimensions or catalog size are inconsistent")
    for filename in (MATRIX, IDS):
        if sha256(directory / filename) != manifest.hashes.get(filename):
            raise ValueError(f"Index checksum mismatch: {filename}")
    ids = ID_LIST.validate_json((directory / IDS).read_bytes())
    if len(ids) != size or len(set(ids)) != size or set(ids) != {movie.id for movie in snapshot.movies}:
        raise ValueError("Index UUIDs are duplicated, missing or unknown in the current catalog")
    with (directory / MATRIX).open("rb") as stream:
        matrix = np.load(stream, allow_pickle=False)
        validate_vectors(matrix, size)
    matrix.setflags(write=False)
    return manifest, ids, matrix


class SemanticSearchEngine:
    def __init__(
        self, snapshot: CatalogSnapshot, ids: list[UUID], matrix: np.ndarray, encoder: TransformerEncoder,
        *, min_similarity: float = DEFAULT_SEMANTIC_MIN_SIMILARITY,
        score_margin: float = DEFAULT_SEMANTIC_SCORE_MARGIN,
    ):
        movies = {movie.id: movie for movie in snapshot.movies}
        if len(ids) != len(movies) or set(ids) != movies.keys() or matrix.shape != (len(ids), EMBEDDING_DIM):
            raise ValueError("Index rows must match the search catalog")
        self.movies = tuple(movies[movie_id] for movie_id in ids)
        self.matrix = matrix
        self.encoder = encoder
        self.encoder_lock = Lock()
        self.min_similarity = min_similarity
        self.score_margin = score_margin
        # First put rows in UUID order so a stable descending score sort keeps the API tie-breaker.
        self.uuid_order = np.asarray(sorted(range(len(ids)), key=ids.__getitem__), dtype=np.intp)

    def search(self, query: str, top_k: int | None = None, filters: SearchFilters | None = None) -> list[SearchResult]:
        request = SearchRequest(query=query, top_k=top_k, filters=filters or SearchFilters())
        if request.top_k is None and is_keyboard_noise(request.query):
            return []
        candidates, scores = self.score_candidates(request.query, request.filters)
        if request.top_k is None:
            cutoff = relevance_threshold(scores, self.min_similarity, self.score_margin)
            selected = np.flatnonzero(scores >= cutoff)
            ranked = selected[np.argsort(-scores[selected], kind="stable")]
        else:
            ranked = np.argsort(-scores, kind="stable")[:request.top_k]
        return [SearchResult(movie_id=self.movies[candidates[row]].id, score=float(scores[row]), rank=rank)
                for rank, row in enumerate(ranked, start=1)]

    def score_candidates(self, query: str, filters: SearchFilters) -> tuple[np.ndarray, np.ndarray]:
        """Return UUID-ordered candidate rows and their cosine scores for a validated query."""
        candidates = self.uuid_order
        if filters.model_dump(exclude_defaults=True):
            candidates = np.fromiter(
                (row for row in candidates if matches_filters(self.movies[row], filters)), dtype=np.intp,
            )
        if candidates.size == 0:
            return candidates, np.empty(0, dtype=np.float32)
        try:
            with self.encoder_lock:
                vectors = self.encoder.encode_queries([query])
            validate_vectors(vectors, 1)
        except (RuntimeError, ValueError, OSError) as error:
            raise SearchUnavailable("Could not encode the query with the local E5 model") from error
        return candidates, np.clip((self.matrix @ vectors[0])[candidates], -1, 1)


def build_search_engine(snapshot: CatalogSnapshot, *, settings: Settings) -> SemanticSearchEngine:
    options = dict(model_name=settings.semantic_model_name, model_revision=settings.semantic_model_revision,
                   max_seq_length=settings.semantic_max_seq_length)
    try:
        _, ids, matrix = load_index(settings.semantic_index_dir, snapshot, **options)
    except (ValueError, OSError, TypeError) as error:
        raise SearchUnavailable(
            f"Cannot load semantic index at {settings.semantic_index_dir}: {error}. "
            "Build a full index from the current catalog using python -m scripts.build_semantic_index; "
            "add --force to replace an old index. See README.md."
        ) from error
    try:
        encoder = TransformerEncoder(**options, device=settings.semantic_device, batch_size=settings.semantic_batch_size)
    except (RuntimeError, ValueError, OSError, ImportError) as error:
        raise SearchUnavailable(
            f"Cannot start local E5 inference: {error}. Install requirements-ml.txt and populate the pinned cache "
            "with --download-model as described in README.md."
        ) from error
    return SemanticSearchEngine(snapshot, ids, matrix, encoder, min_similarity=settings.semantic_min_similarity,
                                score_margin=settings.semantic_score_margin)
