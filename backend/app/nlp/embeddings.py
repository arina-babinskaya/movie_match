"""Trainable Skip-gram embeddings, negative sampling and safe tensor loading."""

from collections.abc import Sequence
from pathlib import Path

import torch
from torch import Tensor, nn
from torch.nn import functional as F

from app.nlp.artifacts import atomic_path, sha256
from app.nlp.tokenizer import PAD_ID, REGULAR_START, VOCABULARY_FILE, WordTokenizer

WEIGHTS_FILE = "embeddings.pt"
CHECKPOINT_FILE = "checkpoint.pt"
FORMAT_VERSION = 1


class SkipGramModel(nn.Module):
    """Two embedding tables, each with shape [vocab_size, embedding_dim]."""

    def __init__(self, vocab_size: int, embedding_dim: int) -> None:
        super().__init__()
        self.center_embeddings = nn.Embedding(vocab_size, embedding_dim, padding_idx=PAD_ID, sparse=True)
        self.context_embeddings = nn.Embedding(vocab_size, embedding_dim, padding_idx=PAD_ID, sparse=True)
        with torch.no_grad():
            scale = 0.5 / embedding_dim
            self.center_embeddings.weight.uniform_(-scale, scale)
            self.center_embeddings.weight[PAD_ID].zero_()
            self.context_embeddings.weight.zero_()

    def forward(self, center_ids: Tensor, positive_ids: Tensor, negative_ids: Tensor) -> tuple[Tensor, Tensor]:
        """Map [B], [B], [B, K] IDs to positive [B] and negative [B, K] scores."""
        centers = self.center_embeddings(center_ids)
        positives = self.context_embeddings(positive_ids)
        negatives = self.context_embeddings(negative_ids)
        return (centers * positives).sum(dim=-1), torch.bmm(negatives, centers.unsqueeze(-1)).squeeze(-1)


def skipgram_loss(positive: Tensor, negative: Tensor) -> Tensor:
    """Average -log sigmoid(positive) - sum log sigmoid(-negative) over pairs."""
    return -(F.logsigmoid(positive) + F.logsigmoid(-negative).sum(dim=1)).mean()


class NegativeSampler:
    """Sample unigram frequency^0.75, conditionally excluding the true context."""

    def __init__(self, frequencies: Sequence[int], device: torch.device) -> None:
        weights = torch.as_tensor(frequencies, dtype=torch.float64, device=device).clone()
        weights[:REGULAR_START] = 0
        if (weights > 0).sum().item() < 2:
            raise ValueError("Negative sampling needs at least two lexical tokens")
        weights.pow_(0.75)
        self.probabilities = weights / weights.sum()
        self.cdf = self.probabilities.cumsum(dim=0)
        self.cdf[-1] = 1.0
        self.lower_cdf = F.pad(self.cdf[:-1], (1, 0))

    def sample(self, positive: Tensor, count: int, generator: torch.Generator) -> Tensor:
        """Draw [B, K] IDs with replacement by removing the positive's CDF interval."""
        start = self.lower_cdf[positive, None]
        end = self.cdf[positive, None]
        mass = end - start
        draws = torch.rand((positive.numel(), count), dtype=self.cdf.dtype,
                           device=positive.device, generator=generator) * (1 - mass)
        # Translate draws above the gap. searchsorted also skips the zero-mass special IDs.
        draws = torch.where(draws < start, draws, (draws + mass).maximum(end))
        return torch.searchsorted(self.cdf, draws.clamp_max(1 - torch.finfo(draws.dtype).eps), right=True)


def save_tensor_state(path: Path, content: dict) -> None:
    with atomic_path(path) as temporary:
        torch.save(content, temporary)


def load_embedding_layer(directory: Path, *, freeze: bool = False) -> tuple[WordTokenizer, nn.Embedding]:
    """Load matched vocabulary and float32 weights into a Transformer-ready lookup layer."""
    vocabulary_path = directory / VOCABULARY_FILE
    tokenizer = WordTokenizer.load(vocabulary_path)
    bundle = torch.load(directory / WEIGHTS_FILE, map_location="cpu", weights_only=True)
    if bundle.get("version") != FORMAT_VERSION or bundle.get("vocabulary_sha256") != sha256(vocabulary_path):
        raise ValueError("The embedding weights do not match this vocabulary")
    weights = bundle["weights"]
    if (not isinstance(weights, Tensor) or weights.dtype != torch.float32 or weights.ndim != 2
            or weights.shape[0] != len(tokenizer) or weights.shape[1] < 1
            or not torch.isfinite(weights).all() or torch.count_nonzero(weights[PAD_ID])):
        raise ValueError("Expected finite float32 vocabulary weights with a zero PAD row")
    return tokenizer, nn.Embedding.from_pretrained(weights, freeze=freeze, padding_idx=PAD_ID)


class EmbeddingInspector:
    """Look up token vectors and compare them by cosine similarity."""

    def __init__(self, tokenizer: WordTokenizer, weights: Tensor) -> None:
        self.tokenizer = tokenizer
        self.weights = weights.detach()
        self.normalized = F.normalize(self.weights, dim=1)

    def token_id(self, text: str) -> int:
        words = self.tokenizer.tokenize(text)
        if len(words) != 1 or (identifier := self.tokenizer.token_to_id.get(words[0], -1)) < REGULAR_START:
            raise KeyError(f"No lexical token in the vocabulary for {text!r}")
        return identifier

    def vector(self, token: str) -> Tensor:
        return self.weights[self.token_id(token)]

    def cosine(self, first: str, second: str) -> float:
        return float(self.normalized[self.token_id(first)] @ self.normalized[self.token_id(second)])

    def nearest(self, token: str, top_k: int = 8) -> list[tuple[str, float]]:
        if top_k < 1:
            raise ValueError("top_k must be positive")
        identifier = self.token_id(token)
        scores = self.normalized @ self.normalized[identifier]
        scores[:REGULAR_START] = -torch.inf
        scores[identifier] = -torch.inf
        ranked = scores.argsort(descending=True, stable=True)[:min(top_k, len(self.tokenizer) - REGULAR_START - 1)]
        return [(self.tokenizer.id_to_token[index], float(scores[index])) for index in ranked.tolist()]
