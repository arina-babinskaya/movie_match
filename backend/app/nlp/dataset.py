"""Parquet-backed sequence batches and bounded-memory Skip-gram pair generation."""

from bisect import bisect_right
from collections.abc import Iterator, Sequence
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
import torch
from torch import Tensor
from torch.utils.data import Dataset, IterableDataset, get_worker_info

from app.nlp.tokenizer import BOS_ID, EOS_ID, PAD_ID, REGULAR_START


class TokenizedMovies(Dataset[dict]):
    """Index Parquet rows while caching only the most recently used row group."""

    def __init__(self, path: Path) -> None:
        self.path = path
        metadata = pq.read_metadata(path)
        self.offsets = [0]
        for group_index in range(metadata.num_row_groups):
            self.offsets.append(self.offsets[-1] + metadata.row_group(group_index).num_rows)
        self._cached_index = -1
        self._cached_rows: list[dict] = []

    def __len__(self) -> int:
        return self.offsets[-1]

    def __getitem__(self, index: int) -> dict:
        if not 0 <= index < len(self):
            raise IndexError(index)
        group = bisect_right(self.offsets, index) - 1
        if group != self._cached_index:
            self._cached_rows = pq.ParquetFile(self.path).read_row_group(group).to_pylist()
            self._cached_index = group
        return self._cached_rows[index - self.offsets[group]]


def collate_fn(movies: Sequence[dict], max_seq_length: int = 256) -> dict[str, Tensor]:
    """Pad to the longest clipped sequence and return long IDs and a 1/0 attention mask."""
    if not movies or max_seq_length < 2:
        raise ValueError("The batch must be nonempty and max_seq_length must be at least two")
    sequences = [movie["token_ids"] for movie in movies]
    length = min(max_seq_length, max(map(len, sequences)))
    input_ids = torch.full((len(sequences), length), PAD_ID, dtype=torch.long)
    attention_mask = torch.zeros_like(input_ids)
    for index, sequence in enumerate(sequences):
        if len(sequence) < 2 or sequence[0] != BOS_ID or sequence[-1] != EOS_ID or PAD_ID in sequence:
            raise ValueError("Expected unpadded sequences with BOS and EOS boundaries")
        clipped = sequence if len(sequence) <= length else [*sequence[:length - 1], EOS_ID]
        input_ids[index, :len(clipped)] = torch.as_tensor(clipped, dtype=torch.long)
        attention_mask[index, :len(clipped)] = 1
    return {"input_ids": input_ids, "attention_mask": attention_mask}


def retention_probabilities(frequencies: Sequence[int], threshold: float) -> np.ndarray:
    """Return the Word2Vec keep probability for each lexical token ID."""
    probabilities = np.zeros(len(frequencies), dtype=np.float64)
    counts = np.asarray(frequencies[REGULAR_START:], dtype=np.float64)
    probabilities[REGULAR_START:] = 1
    if threshold > 0 and counts.size:
        ratio = threshold / (counts / counts.sum())
        probabilities[REGULAR_START:] = np.minimum(1, np.sqrt(ratio) + ratio)
    return probabilities


def context_pairs(token_ids: np.ndarray, movie_ids: np.ndarray, window_size: int) -> np.ndarray:
    """Enumerate both directions of each within-film context pair in one bounded group."""
    pairs = []
    for offset in range(1, min(window_size + 1, len(token_ids))):
        same_movie = movie_ids[:-offset] == movie_ids[offset:]
        left, right = token_ids[:-offset][same_movie], token_ids[offset:][same_movie]
        pairs.extend((np.column_stack((left, right)), np.column_stack((right, left))))
    return np.concatenate(pairs, axis=0) if pairs else np.empty((0, 2), dtype=token_ids.dtype)


class SkipGramBatches(IterableDataset[Tensor]):
    """Shuffle one Parquet row group at a time, yielding [batch, 2] long ID tensors."""

    def __init__(self, path: Path, frequencies: Sequence[int], *, window_size: int, batch_size: int,
                 subsample: float, seed: int, epoch: int) -> None:
        self.path = path
        self.window_size = window_size
        self.batch_size = batch_size
        self.probabilities = retention_probabilities(frequencies, subsample)
        self.subsample = subsample
        self.seed = seed
        self.epoch = epoch

    def __iter__(self) -> Iterator[Tensor]:
        parquet = pq.ParquetFile(self.path)
        groups = np.random.default_rng([self.seed, self.epoch]).permutation(parquet.num_row_groups)
        worker = get_worker_info()
        if worker is not None:
            groups = groups[worker.id::worker.num_workers]
        for group in groups.tolist():
            rng = np.random.default_rng([self.seed, self.epoch, group])
            sequences = parquet.read_row_group(group, columns=["token_ids"]).column(0).combine_chunks()
            offsets = sequences.offsets.to_numpy()
            ids = sequences.values.to_numpy()[offsets[0]:offsets[-1]]
            movies = np.repeat(np.arange(len(sequences), dtype=np.int32), np.diff(offsets))
            if ids.size and (ids.min() < 0 or ids.max() >= self.probabilities.size):
                raise ValueError("Tokenized corpus contains IDs outside its vocabulary")
            keep = ids >= REGULAR_START
            if self.subsample:
                keep &= rng.random(ids.size) < self.probabilities[ids]
            pairs = context_pairs(ids[keep], movies[keep], self.window_size)
            rng.shuffle(pairs, axis=0)
            for start in range(0, len(pairs), self.batch_size):
                yield torch.as_tensor(pairs[start:start + self.batch_size], dtype=torch.long)
