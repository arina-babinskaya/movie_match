"""Inspect learned token neighbors and cosine similarities without a search backend."""

import argparse
import json
from pathlib import Path

from app.nlp.artifacts import write_json
from app.nlp.embeddings import EmbeddingInspector, load_embedding_layer
from scripts.prepare_nlp_dataset import DEFAULT_OUTPUT
from scripts.train_embeddings import TRAINING_REPORT

WORDS = ("space", "astronaut", "detective", "murder", "love", "war", "robot", "magic")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--tokens", nargs="+", default=WORDS)
    parser.add_argument("--compare", nargs=2, action="append", default=[])
    parser.add_argument("--top-k", type=int, default=8)
    parser.add_argument("--output", type=Path, help="optional JSON report path")
    args = parser.parse_args()
    try:
        tokenizer, layer = load_embedding_layer(args.data_dir, freeze=True)
        inspector = EmbeddingInspector(tokenizer, layer.weight)
        report = json.loads((args.data_dir / TRAINING_REPORT).read_text(encoding="utf-8"))
        result = {"training_status": report["status"], "completed_epochs": report["completed_epochs"],
                  "neighbors": {}, "similarities": []}
        for token in args.tokens:
            try:
                result["neighbors"][token] = [{"token": neighbor, "cosine": score}
                                               for neighbor, score in inspector.nearest(token, args.top_k)]
            except KeyError:
                result["neighbors"][token] = None
        for first, second in args.compare:
            try:
                score = inspector.cosine(first, second)
            except KeyError:
                score = None
            result["similarities"].append({"tokens": [first, second], "cosine": score})
        if args.output:
            write_json(args.output, result)
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
