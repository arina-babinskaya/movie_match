from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from app.contracts import Movie, SearchFilters, SearchResult


@dataclass(frozen=True)
class CatalogSnapshot:
    revision: str
    movies: tuple[Movie, ...]


class SearchUnavailable(RuntimeError):
    """The implementation could not load its index or execute a search."""


class SearchEngine(Protocol):
    def search(
        self, query: str, top_k: int = 10, filters: SearchFilters | None = None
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


def load_factory(name: str) -> EngineFactory:
    from importlib import import_module

    if name == "mock":
        from app.search.mock import MockSearchEngine

        return MockSearchEngine
    module, separator, attribute = name.partition(":")
    if not separator:
        raise ValueError("SEARCH_ENGINE must be mock or package.module:factory")
    factory = getattr(import_module(module), attribute)
    if not callable(factory):
        raise TypeError("Configured search engine factory must be callable")
    return factory
