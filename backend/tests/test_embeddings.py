import json
from uuid import UUID

import pytest

torch = pytest.importorskip("torch")
pytest.importorskip("pyarrow")

from app.nlp.artifacts import sha256
from app.nlp.dataset import collate_fn
from app.nlp.embeddings import (
    CHECKPOINT_FILE, FORMAT_VERSION, WEIGHTS_FILE, EmbeddingInspector, NegativeSampler, SkipGramModel,
    load_embedding_layer, save_tensor_state, skipgram_loss,
)
from app.nlp.tokenizer import VOCABULARY_FILE, TokenizerConfig, WordTokenizer
from scripts.prepare_nlp_dataset import prepare
from scripts.train_embeddings import TrainConfig, train


def test_negative_sampler_excludes_special_and_true_context_and_uses_frequency_power():
    sampler = NegativeSampler([50, 50, 50, 50, 50, 1, 16, 5], torch.device("cpu"))
    positive = torch.full((20_000,), 7, dtype=torch.long)
    negatives = sampler.sample(positive, 2, torch.Generator().manual_seed(42))
    assert negatives.shape == (20_000, 2) and negatives.dtype == torch.long
    assert set(negatives.unique().tolist()) == {5, 6}
    assert float((negatives == 6).float().mean()) == pytest.approx(8 / 9, abs=0.012)
    assert torch.equal(negatives, sampler.sample(positive, 2, torch.Generator().manual_seed(42)))


def test_forward_loss_backward_and_updates():
    torch.manual_seed(42)
    model = SkipGramModel(vocab_size=10, embedding_dim=4)
    assert model.center_embeddings.weight.shape == model.context_embeddings.weight.shape == (10, 4)
    centers, positives = torch.tensor([5, 6]), torch.tensor([7, 8])
    negatives = torch.tensor([[6, 9], [5, 7]])
    positive, negative = model(centers, positives, negatives)
    assert positive.shape == (2,) and negative.shape == (2, 2)
    assert skipgram_loss(positive, negative).item() == pytest.approx(3 * torch.log(torch.tensor(2.)).item())
    expected = -(torch.nn.functional.logsigmoid(torch.tensor([0.7, -0.7])) +
                 torch.nn.functional.logsigmoid(-torch.tensor([[0.2, 0.4], [-0.2, -0.4]])).sum(dim=1)).mean()
    actual = skipgram_loss(torch.tensor([0.7, -0.7]), torch.tensor([[0.2, 0.4], [-0.2, -0.4]]))
    torch.testing.assert_close(actual, expected)
    assert torch.isfinite(skipgram_loss(torch.tensor([-10000.]), torch.tensor([[10000.]])))
    optimizer = torch.optim.SparseAdam(model.parameters(), lr=0.01)
    before = [table.detach().clone() for table in model.parameters()]
    for _ in range(3):
        optimizer.zero_grad(set_to_none=True)
        loss = skipgram_loss(*model(centers, positives, negatives))
        loss.backward()
        assert all(t.grad.is_sparse for t in model.parameters())
        optimizer.step()
    assert all(not torch.equal(parameter, old) for parameter, old in zip(model.parameters(), before))
    assert all(torch.count_nonzero(table[0]) == 0 for table in model.parameters())


def test_embedding_loading_lookup_and_cosine(tmp_path):
    tokenizer = WordTokenizer.fit(["space moon car"], TokenizerConfig(min_freq=1))
    vocab = tmp_path / VOCABULARY_FILE
    tokenizer.save(vocab)
    weights = torch.zeros((len(tokenizer), 2), dtype=torch.float32)
    for token, row in {"space": [1., 0.], "moon": [3., 1.], "car": [0., 1.]}.items():
        weights[tokenizer.token_to_id[token]] = torch.tensor(row)
    path = tmp_path / WEIGHTS_FILE
    save_tensor_state(path, {"version": FORMAT_VERSION, "vocabulary_sha256": sha256(vocab), "weights": weights})
    loaded, layer = load_embedding_layer(tmp_path)
    batch = collate_fn([{"token_ids": loaded.encode("space moon")}, {"token_ids": loaded.encode("car")}])
    assert layer(batch["input_ids"]).shape == (2, 4, 2) and layer.weight.requires_grad
    assert torch.equal(layer.weight[0].detach(), torch.zeros(2)) and layer.padding_idx == 0
    assert not load_embedding_layer(tmp_path, freeze=True)[1].weight.requires_grad
    inspector = EmbeddingInspector(loaded, weights)
    assert [token for token, _ in inspector.nearest("space", 2)] == ["moon", "car"]
    assert inspector.cosine("space", "car") == 0
    assert inspector.cosine("space", "moon") == pytest.approx(3 / 10**0.5)
    assert inspector.vector("Space").tolist() == [1., 0.]
    with pytest.raises(KeyError):
        inspector.nearest("missing")
    tokenizer = WordTokenizer.fit(["space moon box"], TokenizerConfig(min_freq=1))
    tokenizer.save(vocab)
    with pytest.raises(ValueError, match="do not match"):
        load_embedding_layer(tmp_path)


def test_checkpoint_resume_is_exact_on_cpu(tmp_path):
    source = tmp_path / "movies.jsonl"
    corpus = ["a small planet a new world", "a tiny robot a new planet", "a clever robot went home"]
    with source.open("w", encoding="utf-8") as stream:
        for index, text in enumerate(corpus, 1):
            stream.write(json.dumps({"id": str(UUID(int=index)), "external_id": f"tmdb:{index}",
                                     "title": f"film {index}", "nlp_text": text}) + "\n")
    continuous, interrupted = tmp_path / "continuous", tmp_path / "interrupted"
    for directory in (continuous, interrupted):
        prepare(source, directory, config=TokenizerConfig(min_freq=1))
    config = TrainConfig(embedding_dim=8, window_size=2, batch_size=5, negative_samples=2, subsample=0)
    cpu = torch.device("cpu")
    expected = train(continuous, config, device=cpu, epochs=2)
    partial = train(interrupted, config, device=cpu, epochs=2, max_steps=3, checkpoint_every=2)
    assert partial["status"] == "step_limit" and partial["completed_steps"] == 3
    resumed = train(interrupted, config, device=cpu, epochs=2, resume=True)
    assert resumed["status"] == "complete" and resumed["completed_epochs"] == 2
    for key in ("completed_steps", "positive_pairs", "last_loss"):
        assert resumed[key] == expected[key]
    assert [entry["mean_loss"] for entry in resumed["epoch_history"]] == [entry["mean_loss"] for entry in expected["epoch_history"]]
    a, b = [torch.load(p / CHECKPOINT_FILE, weights_only=True) for p in (continuous, interrupted)]
    assert a["optimizer"]["state"] and b["optimizer"]["state"]
    for name in a["model"]:
        torch.testing.assert_close(a["model"][name], b["model"][name], rtol=0, atol=0)
    with pytest.raises(ValueError, match="original corpus"):
        train(interrupted, TrainConfig(embedding_dim=9), device=cpu, epochs=2, resume=True)
