import os
import sys
from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy")
torch = pytest.importorskip("torch")

from app.config import E5_MODEL, E5_REVISION
from app.nlp.transformer import EMBEDDING_DIM, TransformerEncoder
from app.search.semantic import validate_vectors


def test_model_options_prefixes_inference_and_normalization(monkeypatch):
    class Model:
        def __init__(self, name, **kwargs):
            self.name, self.options = name, kwargs
            self.max_seq_length = 512
            self.default_prompt_name = "document"
            self.calls = []
            self.training = True

        def get_sentence_embedding_dimension(self):
            return EMBEDDING_DIM

        def eval(self):
            self.training = False

        def encode(self, texts, **kwargs):
            assert not self.training and torch.is_inference_mode_enabled()
            self.calls.append((texts, kwargs))
            return np.ones((len(texts), EMBEDDING_DIM), dtype=np.float64)

    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=Model))
    encoder = TransformerEncoder(device="cpu", batch_size=2, max_seq_length=64)
    assert encoder.model.name == E5_MODEL
    assert encoder.model.options == dict(
        revision=E5_REVISION, device="cpu", local_files_only=True, trust_remote_code=False,
        model_kwargs={"use_safetensors": True, "dtype": "float32"},
    )
    assert encoder.model.default_prompt_name is None and encoder.model.max_seq_length == 64
    batches = [encoder.encode_queries(["  query: passage: космос ", "space"]), encoder.encode_documents(["query: stars"])]
    for vectors, size in zip(batches, (2, 1)):
        validate_vectors(vectors, size)
    assert [call[0] for call in encoder.model.calls] == [["query: космос", "query: space"], ["passage: stars"]]
    assert all(call[1]["batch_size"] == 2 and call[1]["normalize_embeddings"] for call in encoder.model.calls)
    assert encoder.encode_documents([]).shape == (0, EMBEDDING_DIM)
    with pytest.raises(ValueError, match="empty"):
        encoder.encode_queries(["query: "])
    for invalid in (float("nan"), float("inf"), 0):
        encoder.model.encode = lambda *args, **kwargs: np.full((1, EMBEDDING_DIM), invalid)
        with pytest.raises(ValueError, match="invalid"):
            encoder.encode_queries(["space"])


def test_explicit_unavailable_cuda_is_an_error(monkeypatch):
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    with pytest.raises(RuntimeError, match="CUDA was requested"):
        TransformerEncoder(device="cuda")


@pytest.mark.skipif(os.environ.get("E5_REAL_SMOKE") != "1", reason="set E5_REAL_SMOKE=1 with a local E5 cache")
def test_real_pinned_e5_on_cpu():
    encoder = TransformerEncoder(device="cpu")
    texts = ["An astronaut survives on Mars", "A chef prepares a seafood dinner"]
    docs = encoder.encode_documents(texts)
    query = encoder.encode_queries(["Космонавт пытается выжить на Марсе"])
    validate_vectors(docs, 2)
    validate_vectors(query, 1)
    assert (docs @ query[0])[0] > (docs @ query[0])[1]
