"""Unicode word tokenization and a deterministic, frequency-ordered vocabulary."""

import json
import re
import sys
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from app.nlp.artifacts import write_json

SPECIAL_TOKENS = ("[PAD]", "[UNK]", "[BOS]", "[EOS]", "[MASK]")
PAD_ID, UNK_ID, BOS_ID, EOS_ID, MASK_ID = range(len(SPECIAL_TOKENS))
REGULAR_START = len(SPECIAL_TOKENS)
VOCABULARY_FILE = "vocabulary.json"
CONNECTORS = str.maketrans({"’": "'", "ʼ": "'", "‐": "-", "‑": "-"})
MARKS = "".join(chr(code) for code in range(sys.maxunicode + 1) if unicodedata.category(chr(code)).startswith("M"))
WORD = rf"[^\W_](?:[^\W_]|[{MARKS}])*"
TOKEN = re.compile(rf"\d+(?:[.,]\d+)+(?![^\W_])|{WORD}(?:['-]{WORD})*")


@dataclass(frozen=True)
class TokenizerConfig:
    lowercase: bool = True
    min_freq: int = 5
    max_vocab_size: int = 50_000

    def __post_init__(self) -> None:
        if self.min_freq < 1 or self.max_vocab_size < REGULAR_START:
            raise ValueError(f"min_freq must be positive and max_vocab_size must be at least {REGULAR_START}")


def words(text: str, *, lowercase: bool = True) -> list[str]:
    """Split on punctuation while keeping internal name connectors and decimal points."""
    normalized = unicodedata.normalize("NFC", text).translate(CONNECTORS)
    return TOKEN.findall(normalized.lower() if lowercase else normalized)


class WordTokenizer:
    """The same vocabulary drives corpus preparation, inspection and embedding lookup."""

    def __init__(self, config: TokenizerConfig, vocabulary: Sequence[str], frequencies: Sequence[int]) -> None:
        self.config = config
        self.id_to_token = tuple(vocabulary)
        self.frequencies = tuple(frequencies)
        self.token_to_id = {token: index for index, token in enumerate(self.id_to_token)}
        if (self.id_to_token[:REGULAR_START] != SPECIAL_TOKENS or len(self.token_to_id) != len(self.id_to_token)
                or len(self.id_to_token) != len(self.frequencies) or len(self.id_to_token) > config.max_vocab_size
                or any(not isinstance(token, str) or not token for token in self.id_to_token)
                or any(type(count) is not int or count < 0 for count in self.frequencies)
                or self.frequencies[:REGULAR_START] != (0,) * REGULAR_START
                or any(count < config.min_freq for count in self.frequencies[REGULAR_START:])):
            raise ValueError("Invalid vocabulary entries or special token IDs")

    def __len__(self) -> int:
        return len(self.id_to_token)

    @classmethod
    def from_counts(cls, counts: Mapping[str, int], config: TokenizerConfig) -> "WordTokenizer":
        ranked = sorted(((token, count) for token, count in counts.items()
                         if token not in SPECIAL_TOKENS and count >= config.min_freq), key=lambda pair: (-pair[1], pair[0]))
        retained = ranked[:config.max_vocab_size - REGULAR_START]
        return cls(config, [*SPECIAL_TOKENS, *(token for token, _ in retained)],
                   [*([0] * REGULAR_START), *(count for _, count in retained)])

    @classmethod
    def fit(cls, texts: Iterable[str], config: TokenizerConfig = TokenizerConfig()) -> "WordTokenizer":
        counts: Counter[str] = Counter()
        for text in texts:
            counts.update(words(text, lowercase=config.lowercase))
        return cls.from_counts(counts, config)

    def tokenize(self, text: str) -> list[str]:
        return words(text, lowercase=self.config.lowercase)

    def encode(self, text: str, *, add_boundaries: bool = True) -> list[int]:
        ids = [self.token_to_id.get(token, UNK_ID) for token in self.tokenize(text)]
        return [BOS_ID, *ids, EOS_ID] if add_boundaries else ids

    def decode(self, token_ids: Iterable[int], *, skip_boundaries: bool = True) -> str:
        """Display a token sequence, retaining UNK markers and omitting padding and boundaries by default."""
        tokens = []
        for index in token_ids:
            if not 0 <= index < len(self):
                raise ValueError(f"Token ID out of range: {index}")
            if not skip_boundaries or index not in {BOS_ID, EOS_ID, PAD_ID}:
                tokens.append(self.id_to_token[index])
        return " ".join(tokens)

    def save(self, path: Path) -> None:
        write_json(path, {"version": 1, "tokenizer": "unicode_word", "config": {
            "lowercase": self.config.lowercase, "min_freq": self.config.min_freq,
            "max_vocab_size": self.config.max_vocab_size,
        }, "tokens": [{"id": i, "token": token, "frequency": self.frequencies[i]}
                       for i, token in enumerate(self.id_to_token)]})

    @classmethod
    def load(cls, path: Path) -> "WordTokenizer":
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("version") != 1 or payload.get("tokenizer") != "unicode_word":
            raise ValueError(f"Unsupported tokenizer format: {path}")
        records = payload["tokens"]
        if any(record["id"] != index for index, record in enumerate(records)):
            raise ValueError("Vocabulary IDs must be contiguous and ordered")
        return cls(TokenizerConfig(**payload["config"]), [item["token"] for item in records],
                   [item["frequency"] for item in records])
