"""Local inference with the tokenizer, attention mask and pooling supplied by E5."""

import re
from collections.abc import Sequence

import numpy as np

from app.config import E5_MODEL, E5_REVISION

EMBEDDING_DIM = 384
MAX_SEQ_LENGTH = 512
BATCH_SIZE = 32
PREFIX = re.compile(r"^(?:(?:query|passage):\s*)+", flags=re.IGNORECASE)


class TransformerEncoder:
    def __init__(
        self, model_name: str = E5_MODEL, model_revision: str = E5_REVISION,
        *, device: str = "auto", batch_size: int = BATCH_SIZE, max_seq_length: int = MAX_SEQ_LENGTH,
        local_files_only: bool = True,
    ) -> None:
        import torch

        if device not in {"auto", "cpu", "cuda"}:
            raise ValueError("Choose auto, cpu or cuda for E5 inference")
        if not re.fullmatch(r"[a-f0-9]{40}", model_revision):
            raise ValueError("Use an exact 40-character Hugging Face model revision")
        if batch_size < 1 or not 8 <= max_seq_length <= MAX_SEQ_LENGTH:
            raise ValueError("Invalid E5 batch size or sequence length")
        if device == "cuda" and not torch.cuda.is_available():
            raise RuntimeError("CUDA was requested but is unavailable. Check PyTorch CUDA or select --device cpu.")
        self.device = ("cuda" if torch.cuda.is_available() else "cpu") if device == "auto" else device
        self.batch_size = batch_size
        self.precision = "float16" if self.device == "cuda" else "float32"
        from sentence_transformers import SentenceTransformer

        self.model = SentenceTransformer(
            model_name, revision=model_revision, device=self.device, local_files_only=local_files_only,
            trust_remote_code=False, model_kwargs={"use_safetensors": True, "dtype": self.precision},
        )
        self.model.default_prompt_name = None
        if self.model.get_sentence_embedding_dimension() != EMBEDDING_DIM or max_seq_length > self.model.max_seq_length:
            raise ValueError("The configured model does not support the E5 vector or sequence size")
        self.model.max_seq_length = max_seq_length
        self.model.eval()

    def encode_queries(self, texts: Sequence[str]) -> np.ndarray:
        return self._encode(texts, "query")

    def encode_documents(self, texts: Sequence[str]) -> np.ndarray:
        return self._encode(texts, "passage")

    def _encode(self, texts: Sequence[str], kind: str) -> np.ndarray:
        import torch

        if not texts:
            return np.empty((0, EMBEDDING_DIM), dtype=np.float32)
        clean = [PREFIX.sub("", text.strip()).strip() for text in texts]
        if any(not text for text in clean):
            raise ValueError("E5 input text must not be empty")
        with torch.inference_mode():
            vectors = self.model.encode(
                [f"{kind}: {text}" for text in clean], batch_size=self.batch_size,
                show_progress_bar=False, convert_to_numpy=True, normalize_embeddings=True,
            )
        vectors = np.asarray(vectors, dtype=np.float32)
        if vectors.shape != (len(texts), EMBEDDING_DIM) or not np.isfinite(vectors).all():
            raise ValueError("E5 returned an invalid embedding matrix")
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        if not np.isfinite(norms).all() or np.any(norms == 0):
            raise ValueError("E5 returned an invalid vector norm")
        # CUDA inference can normalize in float16. Store unit vectors rounded once in float32.
        return vectors / norms
