"""Train MovieMatch token embeddings with PyTorch Skip-gram and Negative Sampling."""

import argparse
import json
import logging
import math
import random
import signal
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from time import perf_counter

import numpy as np
import torch
from torch.utils.data import DataLoader

from app.nlp.artifacts import lock_output, sha256, write_json
from app.nlp.dataset import SkipGramBatches
from app.nlp.embeddings import (
    CHECKPOINT_FILE, FORMAT_VERSION, WEIGHTS_FILE, NegativeSampler, SkipGramModel, save_tensor_state, skipgram_loss,
)
from app.nlp.tokenizer import PAD_ID, VOCABULARY_FILE, WordTokenizer
from scripts.prepare_nlp_dataset import DEFAULT_OUTPUT, PARQUET_FILE, REPORT_FILE

TRAINING_REPORT = "training_report.json"
LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class TrainConfig:
    embedding_dim: int = 128
    window_size: int = 5
    negative_samples: int = 5
    batch_size: int = 2048
    learning_rate: float = 0.003
    subsample: float = 0.0001
    num_workers: int = 0
    seed: int = 42

    def __post_init__(self) -> None:
        if (min(self.embedding_dim, self.window_size, self.negative_samples, self.batch_size) < 1
                or not math.isfinite(self.learning_rate) or self.learning_rate <= 0
                or not 0 <= self.subsample <= 1 or self.num_workers < 0 or not 0 <= self.seed < 2**32):
            raise ValueError("Invalid embedding dimensions, batch parameters, learning rate, subsampling, workers or seed")


@dataclass
class Progress:
    epoch: int = 0
    batches_in_epoch: int = 0
    pairs_in_epoch: int = 0
    loss_sum: float = 0.0
    last_loss: float | None = None
    total_steps: int = 0
    total_pairs: int = 0
    epoch_seconds: float = 0.0
    training_seconds: float = 0.0
    peak_cuda_bytes: int = 0
    history: list[dict] = field(default_factory=list)


def resolve_device(request: str) -> torch.device:
    if request == "cpu":
        return torch.device("cpu")
    if torch.cuda.is_available():
        return torch.device("cuda")
    if request == "cuda":
        raise ValueError("CUDA was requested but is unavailable in this PyTorch environment")
    return torch.device("cpu")


def train(directory: Path, config: TrainConfig, *, epochs: int = 5, device: torch.device,
          resume: bool = False, max_steps: int | None = None, checkpoint_every: int = 1000,
          log_every: int = 500, should_stop: Callable[[], bool] = lambda: False) -> dict:
    """Train and publish a resumable state and the best available center table."""
    if min(epochs, checkpoint_every, log_every) < 1 or (max_steps is not None and max_steps < 1):
        raise ValueError("Epochs, checkpoint interval, log interval and an optional step cap must be positive")
    with lock_output(directory):
        vocabulary = directory / VOCABULARY_FILE
        parquet = directory / PARQUET_FILE
        checkpoint = directory / CHECKPOINT_FILE
        if not resume and any((directory / name).exists() for name in (CHECKPOINT_FILE, WEIGHTS_FILE, TRAINING_REPORT)):
            raise ValueError("Training output already exists; use --resume to continue it")

        tokenization = json.loads((directory / REPORT_FILE).read_text(encoding="utf-8"))
        fingerprints = {path.name: sha256(path) for path in (vocabulary, parquet)}
        if any(tokenization["files"][name]["sha256"] != digest for name, digest in fingerprints.items()):
            raise ValueError("Corpus files differ from the tokenization manifest")
        tokenizer = WordTokenizer.load(vocabulary)

        random.seed(config.seed)
        np.random.seed(config.seed)
        torch.manual_seed(config.seed)
        if device.type == "cuda":
            torch.cuda.manual_seed_all(config.seed)
            torch.cuda.reset_peak_memory_stats(device)
        else:
            torch.set_num_threads(min(torch.get_num_threads(), 4))

        model = SkipGramModel(len(tokenizer), config.embedding_dim).to(device)
        optimizer = torch.optim.SparseAdam(model.parameters(), lr=config.learning_rate)
        sampler = NegativeSampler(tokenizer.frequencies, device)
        generator = torch.Generator(device=device).manual_seed(config.seed + 1)
        progress = Progress()
        if resume:
            state = torch.load(checkpoint, map_location="cpu", weights_only=True)
            if (state["version"] != FORMAT_VERSION or state["files"] != fingerprints or state["config"] != asdict(config)
                    or state["device_type"] != device.type):
                raise ValueError("Resume needs the original corpus, device type and training settings except the epoch/step limits")
            progress = Progress(**state["progress"])
            if epochs < progress.epoch + bool(progress.batches_in_epoch):
                raise ValueError("Requested epochs precede the checkpoint position")
            model.load_state_dict(state["model"])
            optimizer.load_state_dict(state["optimizer"])
            generator.set_state(state["negative_generator"])
            del state
            LOG.info("Resumed after %s steps in %s completed epochs", progress.total_steps, progress.epoch)

        hardware = torch.cuda.get_device_name(device) if device.type == "cuda" else "CPU"
        LOG.info("%s | %s films | vocabulary %s | %d epochs", hardware, f"{tokenization['films']:,}", len(tokenizer), epochs)
        tick = perf_counter()

        def account_time() -> None:
            nonlocal tick
            now = perf_counter()
            progress.epoch_seconds += now - tick
            progress.training_seconds += now - tick
            tick = now

        def save_checkpoint() -> None:
            for table in (model.center_embeddings.weight, model.context_embeddings.weight):
                if not torch.isfinite(table).all() or torch.count_nonzero(table[PAD_ID]):
                    raise FloatingPointError("Embedding weights are non-finite or the PAD row changed")
            if device.type == "cuda":
                progress.peak_cuda_bytes = max(progress.peak_cuda_bytes, torch.cuda.max_memory_allocated(device))
            save_tensor_state(checkpoint, {
                "version": FORMAT_VERSION, "files": fingerprints, "config": asdict(config), "device_type": device.type,
                "progress": asdict(progress), "model": model.state_dict(), "optimizer": optimizer.state_dict(),
                "negative_generator": generator.get_state(),
            })

        status = "complete"
        while progress.epoch < epochs:
            if should_stop() or (max_steps is not None and progress.total_steps >= max_steps):
                status = "interrupted" if should_stop() else "step_limit"
                break
            data = SkipGramBatches(parquet, tokenizer.frequencies, window_size=config.window_size,
                                   batch_size=config.batch_size, subsample=config.subsample, seed=config.seed, epoch=progress.epoch)
            batches = DataLoader(data, batch_size=None, num_workers=config.num_workers, pin_memory=device.type == "cuda",
                                 generator=torch.Generator().manual_seed(config.seed + progress.epoch))
            last_index = 0
            for batch_index, pairs in enumerate(batches, 1):
                last_index = batch_index
                if should_stop():
                    status = "interrupted"
                    break
                if batch_index <= progress.batches_in_epoch:
                    continue
                centers, context = pairs.to(device, non_blocking=True).unbind(dim=1)
                negatives = sampler.sample(context, config.negative_samples, generator)
                optimizer.zero_grad(set_to_none=True)
                loss = skipgram_loss(*model(centers, context, negatives))
                value = loss.detach().item()
                if not math.isfinite(value):
                    raise FloatingPointError(f"Non-finite loss at global step {progress.total_steps + 1}")
                loss.backward()
                optimizer.step()

                size = centers.numel()
                progress.total_steps += 1
                progress.total_pairs += size
                progress.batches_in_epoch = batch_index
                progress.pairs_in_epoch += size
                progress.loss_sum += value * size
                progress.last_loss = value
                if progress.total_steps % log_every == 0:
                    LOG.info("Epoch %d/%d | step %d | pairs %s | loss %.4f | mean %.4f",
                             progress.epoch + 1, epochs, progress.total_steps, f"{progress.total_pairs:,}",
                             value, progress.loss_sum / progress.pairs_in_epoch)
                if progress.total_steps % checkpoint_every == 0:
                    account_time()
                    save_checkpoint()
                if max_steps is not None and progress.total_steps >= max_steps:
                    status = "step_limit"
                    break
            account_time()
            if status != "complete":
                break
            if not progress.pairs_in_epoch or last_index != progress.batches_in_epoch:
                raise ValueError("No training pairs or incorrect epoch position; check the corpus, vocabulary and settings")
            progress.epoch += 1
            average = progress.loss_sum / progress.pairs_in_epoch
            progress.history.append({"epoch": progress.epoch, "mean_loss": average, "last_loss": progress.last_loss,
                                     "pairs": progress.pairs_in_epoch, "batches": progress.batches_in_epoch,
                                     "seconds": progress.epoch_seconds})
            LOG.info("Epoch %d/%d complete | mean %.4f | %.1f s", progress.epoch, epochs, average, progress.epoch_seconds)
            progress.batches_in_epoch = progress.pairs_in_epoch = 0
            progress.loss_sum = progress.epoch_seconds = 0.0
            save_checkpoint()

        save_checkpoint()
        save_tensor_state(directory / WEIGHTS_FILE, {
            "version": FORMAT_VERSION, "vocabulary_sha256": fingerprints[VOCABULARY_FILE],
            "weights": model.center_embeddings.weight.detach().cpu(),
        })
        report = {
            "version": FORMAT_VERSION, "status": status, "device": str(device), "hardware": hardware,
            "torch_version": str(torch.__version__), "cuda_version": torch.version.cuda,
            "configuration": asdict(config) | {"epochs": epochs}, "films": tokenization["films"],
            "input_hashes": fingerprints, "text_field": tokenization["text_field"],
            "shape": [len(tokenizer), config.embedding_dim], "trainable_parameters": sum(p.numel() for p in model.parameters()),
            "completed_epochs": progress.epoch, "completed_steps": progress.total_steps, "positive_pairs": progress.total_pairs,
            "elapsed_seconds": progress.training_seconds, "peak_cuda_allocated_bytes": progress.peak_cuda_bytes,
            "last_loss": progress.last_loss, "epoch_history": progress.history,
            "partial_epoch": {"steps": progress.batches_in_epoch, "pairs": progress.pairs_in_epoch,
                              "mean_loss": progress.loss_sum / progress.pairs_in_epoch} if progress.pairs_in_epoch else None,
            "files": {name: (directory / name).stat().st_size for name in (WEIGHTS_FILE, CHECKPOINT_FILE)},
        }
        write_json(directory / TRAINING_REPORT, report)
        return report


def main() -> None:
    defaults = TrainConfig()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--embedding-dim", type=int, default=defaults.embedding_dim)
    parser.add_argument("--window-size", type=int, default=defaults.window_size)
    parser.add_argument("--negative-samples", type=int, default=defaults.negative_samples)
    parser.add_argument("--batch-size", type=int, default=defaults.batch_size)
    parser.add_argument("--learning-rate", type=float, default=defaults.learning_rate)
    parser.add_argument("--subsample", type=float, default=defaults.subsample, help="keep probability threshold; 0 disables subsampling")
    parser.add_argument("--num-workers", type=int, default=defaults.num_workers)
    parser.add_argument("--seed", type=int, default=defaults.seed)
    parser.add_argument("--epochs", type=int, default=5)
    parser.add_argument("--device", choices=("auto", "cpu", "cuda"), default="auto")
    parser.add_argument("--resume", action="store_true", help="continue checkpoint.pt in --data-dir")
    parser.add_argument("--max-steps", type=int, help="global step limit for short runs or intentional pauses")
    parser.add_argument("--checkpoint-every", type=int, default=1000)
    parser.add_argument("--log-every", type=int, default=500)
    args = parser.parse_args()
    stopped = False

    def stop_after_batch(*_) -> None:
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGINT, stop_after_batch)
    signal.signal(signal.SIGTERM, stop_after_batch)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    try:
        config = TrainConfig(**{key: getattr(args, key) for key in asdict(defaults)})
        report = train(args.data_dir, config, epochs=args.epochs, device=resolve_device(args.device), resume=args.resume,
                       max_steps=args.max_steps, checkpoint_every=args.checkpoint_every, log_every=args.log_every,
                       should_stop=lambda: stopped)
    except (OSError, ValueError, FloatingPointError, RuntimeError) as error:
        parser.exit(1, f"{error}\n")
    LOG.info("%s | %d epochs | %d steps | %.1f s", report["status"], report["completed_epochs"],
             report["completed_steps"], report["elapsed_seconds"])


if __name__ == "__main__":
    main()
