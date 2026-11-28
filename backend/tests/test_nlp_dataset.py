import json
from collections import Counter
from types import SimpleNamespace
from uuid import UUID

import pytest

torch = pytest.importorskip("torch")
np = pytest.importorskip("numpy")
pq = pytest.importorskip("pyarrow.parquet")
pa = pytest.importorskip("pyarrow")

from app.nlp import dataset
from app.nlp.dataset import SkipGramBatches, TokenizedMovies, collate_fn, context_pairs
from app.nlp.tokenizer import BOS_ID, EOS_ID, UNK_ID, TokenizerConfig, WordTokenizer
from scripts.prepare_nlp_dataset import PARQUET_FILE, SCHEMA, prepare


def test_prepare_preserves_movie_identity_and_full_sequences(tmp_path):
    source = tmp_path / "movies.jsonl"
    a, b = str(UUID(int=1)), str(UUID(int=2))
    rows = [{"id": a, "external_id": "tmdb:4", "title": "Ёлки", "nlp_plot_text": "не сдавайся " * 150, "nlp_text": "tag"},
            {"id": b, "external_id": "tmdb:9", "title": "Voyage", "nlp_plot_text": "не редко", "nlp_text": "tag"}]
    original = "\n".join(json.dumps(row, ensure_ascii=False) for row in rows).encode("utf-8")
    source.write_bytes(original)
    output = tmp_path / "prepared"
    report = prepare(source, output, text_field="nlp_plot_text", config=TokenizerConfig(min_freq=2))
    assert source.read_bytes() == original
    assert report["films"] == 2 and report["lexical_tokens"] == 302 and report["unknown_tokens"] == 1
    assert report["vocabulary_size"] == 7 and report["unique_lexical_tokens_before_filter"] == 3
    movies = TokenizedMovies(output / PARQUET_FILE)
    assert len(movies) == 2
    assert [(movies[i]["id"], movies[i]["external_id"], movies[i]["title"]) for i in range(2)] == [
        (row["id"], row["external_id"], row["title"]) for row in rows]
    tokenizer = WordTokenizer.load(output / "vocabulary.json")
    assert movies[0]["token_count"] == 302 and movies[0]["token_ids"] == tokenizer.encode(rows[0]["nlp_plot_text"])
    assert movies[1]["token_ids"][-2] == UNK_ID
    with pytest.raises(ValueError, match="already exists"):
        prepare(source, output)
    source.write_bytes(original + b"\n" + original.splitlines()[0])
    with pytest.raises(ValueError, match="Duplicate movie identifiers"):
        prepare(source, tmp_path / "duplicate")


def test_collate_padding_truncation_and_mask():
    data = [{"token_ids": [BOS_ID, 5, 6, 7, EOS_ID]}, {"token_ids": [BOS_ID, 9, EOS_ID]}]
    batch = collate_fn(data, max_seq_length=4)
    assert batch["input_ids"].dtype == batch["attention_mask"].dtype == torch.long
    assert batch["input_ids"].tolist() == [[BOS_ID, 5, 6, EOS_ID], [BOS_ID, 9, EOS_ID, 0]]
    assert batch["attention_mask"].tolist() == [[1, 1, 1, 1], [1, 1, 1, 0]]
    assert collate_fn(data, max_seq_length=2)["input_ids"].tolist() == [[BOS_ID, EOS_ID], [BOS_ID, EOS_ID]]
    assert data[0]["token_ids"] == [BOS_ID, 5, 6, 7, EOS_ID]


def test_context_window_and_worker_shards(tmp_path, monkeypatch):
    tokens, films = np.asarray([5, 6, 7, 8, 9, 10]), np.asarray([0, 0, 0, 1, 1, 1])
    pairs = Counter(map(tuple, context_pairs(tokens, films, 2).tolist()))
    assert set(pairs) == {(a, b) for group in ([5, 6, 7], [8, 9, 10]) for a in group for b in group if a != b}
    assert all(count == 1 for count in pairs.values())
    path = tmp_path / "sequences.parquet"
    rows = [{"id": str(i), "external_id": f"tmdb:{i}", "title": "t", "token_count": 6,
             "token_ids": [BOS_ID, ids[0], UNK_ID, ids[1], ids[2], EOS_ID]}
            for i, ids in enumerate(([5, 6, 7], [8, 9, 10]), 1)]
    pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMA), path, row_group_size=1)
    stream = SkipGramBatches(path, [0] * 5 + [3] * 6, window_size=2, batch_size=3, subsample=0, seed=42, epoch=0)

    def collect():
        return Counter(tuple(pair) for batch in stream for pair in batch.tolist())

    assert collect() == pairs
    shards = []
    for identifier in (0, 1):
        monkeypatch.setattr(dataset, "get_worker_info", lambda: SimpleNamespace(id=identifier, num_workers=2))
        shards.append(collect())
    assert not (shards[0] & shards[1]) and shards[0] + shards[1] == pairs
