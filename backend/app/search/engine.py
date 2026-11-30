from collections.abc import Callable, Iterable
from dataclasses import dataclass
from hashlib import sha256
from typing import Protocol

from pydantic import TypeAdapter

from app.config import Settings
from app.contracts import Movie, SearchFilters, SearchResult


@dataclass(frozen=True)
class CatalogSnapshot:
    revision: str
    movies: tuple[Movie, ...]


def snapshot_from_movies(movies: Iterable[Movie]) -> CatalogSnapshot:
    """Hash the compact Movie JSON array in the supplied order without materializing the JSON."""
    adapter = TypeAdapter(Movie)
    digest = sha256(b"[")
    result = []
    for movie in movies:
        if result:
            digest.update(b",")
        digest.update(adapter.dump_json(movie))
        result.append(movie)
    digest.update(b"]")
    return CatalogSnapshot(digest.hexdigest(), tuple(result))


class SearchUnavailable(RuntimeError):
    """The implementation could not load its index or execute a search."""


class SearchEngine(Protocol):
    def search(
        self, query: str, top_k: int | None = None, filters: SearchFilters | None = None
    ) -> list[SearchResult]: ...


EngineFactory = Callable[[CatalogSnapshot], SearchEngine]


def matches_filters(movie: Movie, filters: SearchFilters) -> bool:
    year = movie.release_year
    rating = movie.rating
    return (
        set(filters.genres).issubset(movie.genres)
        and (filters.year_from is None or (year is not None and year >= filters.year_from))
        and (filters.year_to is None or (year is not None and year <= filters.year_to))
        and (filters.min_rating is None or (rating is not None and rating >= filters.min_rating))
        and (filters.original_language is None or movie.original_language == filters.original_language)
    )


def load_factory(name: str, settings: Settings | None = None) -> EngineFactory:
    from importlib import import_module

    if name == "mock":
        from app.search.mock import MockSearchEngine

        return MockSearchEngine
    if name == "semantic":
        from functools import partial

        try:
            from app.search.semantic import build_search_engine
        except ImportError as error:
            raise SearchUnavailable("Install requirements-ml.txt to use SEARCH_ENGINE=semantic") from error
        return partial(build_search_engine, settings=settings or Settings())
    module, separator, attribute = name.partition(":")
    if not separator:
        raise ValueError("SEARCH_ENGINE must be mock, semantic or package.module:factory")
    factory = getattr(import_module(module), attribute)
    if not callable(factory):
        raise TypeError("Configured search engine factory must be callable")
    return factory
