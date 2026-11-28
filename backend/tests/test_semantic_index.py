import importlib.metadata
import json
from dataclasses import replace
from uuid import UUID

import pytest

np = pytest.importorskip("numpy")
pa = pytest.importorskip("pyarrow")
pq = pytest.importorskip("pyarrow.parquet")
pytest.importorskip("torch")
pytest.importorskip("psutil")

from app.nlp.artifacts import sha256, write_json
from app.nlp.transformer import EMBEDDING_DIM
from app.search.semantic import IDS, MANIFEST, MATRIX, load_index
from scripts.build_semantic_index import BuildOptions, build_index, format_movie_text, model_options, read_corpus


class Encoder:
    device = "cpu"
    precision = "float32"

    def __init__(self, **options):
        self.batch_size = options["batch_size"]

    def encode_documents(self, texts):
        vectors = np.zeros((len(texts), EMBEDDING_DIM), np.float32)
        for i, text in enumerate(texts):
            vectors[i, int(text[0])] = 1
        return vectors


class StopAfterOne(Encoder):
    def encode_documents(self, texts):
        if getattr(self, "encoded", False):
            raise RuntimeError("simulated interruption")
        self.encoded = True
        return super().encode_documents(texts)


def corpus(path, suffix=""):
    entries = [dict(id=str(UUID(int=i)), external_id=f"tmdb:{i}", title=f"{i} Film{suffix}",
                    overview="Main story" * i, genres=["sci-fi", "drama"], genre_names=["Science Fiction", "Drama"],
                    release_year=2000, original_title=None, original_language="en", rating=7.0, poster_url=None,
                    tagline="A story", directors=["Director"], cast=[f"Actor {n}" for n in range(8)], keywords=["space"])
               for i in (3, 1, 2)]
    pq.write_table(pa.Table.from_pylist(entries), path)


@pytest.fixture
def options(tmp_path, monkeypatch):
    monkeypatch.setattr(importlib.metadata, "version", lambda name: "fixture")
    source = tmp_path / "catalog.parquet"
    corpus(source)
    return BuildOptions(source=source, output=tmp_path / "index", device="cpu", batch_size=1)


def load(options, **overrides):
    snapshot, _, _ = read_corpus(options.source, options.limit)
    return load_index(options.output, snapshot, **(model_options(options) | overrides))


def test_text_uses_plot_first_and_caps_metadata():
    text = format_movie_text(dict(title="Voyage", overview="  Ocean\n   crossing   ", tagline="The mist",
                                 genre_names=["Drama"], keywords=["sailing"],
                                 directors=["A Director"], cast=[f"Actor {i}" for i in range(8)], rating=10))
    assert text.splitlines()[:2] == ["Voyage", "Ocean crossing"]
    assert "Actor 4" in text and "Actor 5" not in text and "10" not in text


def test_save_load_rows_checksums_and_compatibility(options):
    build_index(options, encoder_factory=Encoder)
    manifest, ids, vectors = load(options)
    assert manifest.indexed_all_movies and manifest.source_movies == 3
    assert [np.argmax(row) for row in vectors] == [movie_id.int for movie_id in ids]
    assert manifest.hashes[MATRIX] == sha256(options.output / MATRIX)
    with pytest.raises(ValueError, match="model"):
        load(options, model_revision="a" * 40)
    corpus(options.source, " revised")
    with pytest.raises(ValueError, match="different catalog revision"):
        load(options)


def test_refuses_duplicate_unknown_and_corrupt_rows(options):
    build_index(options, encoder_factory=Encoder)
    manifest, ids, _ = load(options)
    for replacement in (ids[0], UUID(int=999)):
        write_json(options.output / IDS, [str(i) for i in [*ids[:2], replacement]])
        manifest.hashes[IDS] = sha256(options.output / IDS)
        write_json(options.output / MANIFEST, manifest.model_dump())
        with pytest.raises(ValueError, match="UUID"):
            load(options)
    write_json(options.output / IDS, list(map(str, ids)))
    manifest.hashes[IDS] = sha256(options.output / IDS)
    write_json(options.output / MANIFEST, manifest.model_dump())
    (options.output / MATRIX).write_bytes(b"corruption")
    with pytest.raises(ValueError, match="checksum mismatch"):
        load(options)


def test_resume_does_not_publish_partial_or_replace_existing_on_failure(options):
    build_index(options, encoder_factory=Encoder)
    original = {file.name: sha256(file) for file in options.output.iterdir()}
    with pytest.raises(ValueError, match="cannot replace a full index"):
        build_index(replace(options, force=True, limit=2), encoder_factory=Encoder)
    with pytest.raises(RuntimeError, match="interruption"):
        build_index(replace(options, force=True), encoder_factory=StopAfterOne)
    assert original == {file.name: sha256(file) for file in options.output.iterdir()}
    progress = options.output.with_name(".index.build") / "progress.json"
    assert json.loads(progress.read_bytes())["done"] == 1
    with pytest.raises(ValueError, match="different catalog"):
        build_index(replace(options, resume=True, max_seq_length=64), encoder_factory=Encoder)
    build_index(replace(options, resume=True), encoder_factory=Encoder)
    assert not progress.exists()
    assert load(options)[0].hashes[MATRIX] == original[MATRIX]


def test_refuses_unfinished_changed_vectors_and_smoke_index(options):
    with pytest.raises(RuntimeError, match="interruption"):
        build_index(options, encoder_factory=StopAfterOne)
    assert not options.output.exists()
    candidate = options.output.with_name(".index.build") / "candidate" / MATRIX
    matrix = np.load(candidate, mmap_mode="r+", allow_pickle=False)
    matrix[0] = np.zeros(EMBEDDING_DIM)
    matrix[0, 8] = 1
    matrix.flush()
    del matrix
    with pytest.raises(ValueError, match="checksum mismatch"):
        build_index(replace(options, resume=True), encoder_factory=Encoder)
    limited = replace(options, force=True, limit=2)
    build_index(limited, encoder_factory=Encoder)
    with pytest.raises(ValueError, match="limit-movies"):
        load(limited)
    assert load(limited, allow_partial=True)[0].shape == (2, EMBEDDING_DIM)
