"""Compare search engines on independently labeled Russian and English movie queries."""

import argparse
import json
from math import log2
from pathlib import Path
from statistics import mean
from time import perf_counter
from typing import Literal
from uuid import UUID

import numpy as np
from pydantic import BaseModel, Field, TypeAdapter

from app.config import E5_INDEX_DIR, Settings
from app.contracts import SearchFilters, SearchRequest
from app.nlp.artifacts import write_json
from app.search.engine import CatalogSnapshot, SearchEngine, load_factory, matches_filters
from scripts.build_semantic_index import DEFAULT_SOURCE, read_corpus

DEFAULT_QUERIES = Path(__file__).resolve().parents[1] / "evaluation" / "semantic_queries.json"
DEFAULT_REPORT = E5_INDEX_DIR.parents[1] / "evaluation" / "semantic_report.json"


class RelevantMovie(BaseModel):
    id: UUID
    title: str


class LabeledQuery(BaseModel):
    id: str
    language: Literal["ru", "en"]
    category: str
    query: str
    filters: SearchFilters = Field(default_factory=SearchFilters)
    relevant: list[RelevantMovie] = Field(min_length=1)


def ranking_metrics(ranked: list[UUID], relevant: set[UUID]) -> dict[str, float]:
    metrics = {}
    for k in (5, 10):
        hits = len(relevant.intersection(ranked[:k]))
        metrics[f"HitRate@{k}"] = float(hits > 0)
        metrics[f"Recall@{k}"] = hits / len(relevant)
    gains = [1 / log2(rank + 1) for rank, movie_id in enumerate(ranked[:10], 1) if movie_id in relevant]
    ideal = sum(1 / log2(rank + 1) for rank in range(1, min(len(relevant), 10) + 1))
    metrics["MRR@10"] = next((1 / rank for rank, movie_id in enumerate(ranked[:10], 1) if movie_id in relevant), 0.0)
    metrics["nDCG@10"] = sum(gains) / ideal
    return metrics


def evaluate(engine: SearchEngine, snapshot: CatalogSnapshot, queries: list[LabeledQuery]) -> dict:
    movies = {movie.id: movie for movie in snapshot.movies}
    warmup = queries[0]
    engine.search(warmup.query, top_k=10, filters=warmup.filters)
    examples = []
    for item in queries:
        start = perf_counter()
        hits = engine.search(item.query, top_k=10, filters=item.filters)
        latency_ms = (perf_counter() - start) * 1000
        ranked = [hit.movie_id for hit in hits]
        if len(ranked) != len(set(ranked)) or len(ranked) > 10 or not all(
            movie_id in movies and matches_filters(movies[movie_id], item.filters) for movie_id in ranked
        ):
            raise ValueError(f"Search engine returned invalid results for {item.id}")
        examples.append(dict(
            id=item.id, language=item.language, category=item.category, query=item.query, latency_ms=latency_ms,
            filters=item.filters.model_dump(exclude_defaults=True),
            relevant=[label.model_dump(mode="json") for label in item.relevant],
            metrics=ranking_metrics(ranked, {label.id for label in item.relevant}),
            top=[dict(id=str(hit.movie_id), title=movies[hit.movie_id].title, score=hit.score) for hit in hits],
        ))

    groups = {}
    for language in ("all", "ru", "en"):
        rows = [row for row in examples if language == "all" or row["language"] == language]
        if not rows:
            continue
        times = [row["latency_ms"] for row in rows]
        groups[language] = dict(queries=len(rows), metrics={
            key: mean(row["metrics"][key] for row in rows) for key in rows[0]["metrics"]
        }, latency_ms=dict(mean=mean(times), p50=float(np.percentile(times, 50)), p95=float(np.percentile(times, 95))))
    return dict(groups=groups, queries=examples)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--index-dir", type=Path)
    parser.add_argument("--queries", type=Path, default=DEFAULT_QUERIES)
    parser.add_argument("--output", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--device", choices=("auto", "cpu", "cuda"), default="cpu")
    parser.add_argument("--engine", action="append", help="repeat to compare engines; defaults to semantic and mock")
    args = parser.parse_args()
    try:
        snapshot, _, _ = read_corpus(args.input)
        settings = Settings(semantic_device=args.device)
        if args.index_dir is not None:
            settings.semantic_index_dir = args.index_dir
        queries = TypeAdapter(list[LabeledQuery]).validate_json(args.queries.read_bytes())
        if len(queries) < 30 or {item.language for item in queries} != {"ru", "en"} or len({item.id for item in queries}) != len(queries):
            raise ValueError("Supply at least 30 uniquely identified queries covering Russian and English")
        movies = {movie.id: movie for movie in snapshot.movies}
        for item in queries:
            SearchRequest(query=item.query, filters=item.filters)
            if len({label.id for label in item.relevant}) != len(item.relevant) or any(
                label.id not in movies or movies[label.id].title != label.title
                or not matches_filters(movies[label.id], item.filters) for label in item.relevant
            ):
                raise ValueError(f"Invalid, duplicate or ineligible catalog labels in {item.id}")
        engines = {}
        for name in args.engine or ("semantic", "mock"):
            engine = load_factory(name, settings)(snapshot)
            engines[name] = evaluate(engine, snapshot, queries)
            print(f"{name}\n{json.dumps(engines[name]['groups'], indent=2)}", flush=True)
            del engine
        args.output.parent.mkdir(parents=True, exist_ok=True)
        write_json(args.output, dict(
            catalog_revision=snapshot.revision, movies=len(snapshot.movies), device=args.device,
            model=settings.semantic_model_name, model_revision=settings.semantic_model_revision,
            latency_scope="warm in-process search, including filters and query encoding", engines=engines,
        ))
        print(f"Full evaluation, including ranked results: {args.output}")
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"Evaluation failed: {error}\n")


if __name__ == "__main__":
    main()
