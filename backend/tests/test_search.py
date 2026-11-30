from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from app.contracts import Movie, SearchFilters, SearchRequest, SearchResult
from app.search.engine import CatalogSnapshot, SearchEngine, load_factory

DATA = Path(__file__).parents[1] / "app/data/movies.json"


def demo_engine() -> SearchEngine:
    movies = tuple(TypeAdapter(list[Movie]).validate_json(DATA.read_bytes()))
    return load_factory("mock")(CatalogSnapshot("test-fixture", movies))


@pytest.mark.parametrize("query", ["", " ", "\t\n", "x" * 1001])
def test_invalid_query(query: str) -> None:
    with pytest.raises(ValidationError):
        SearchRequest(query=query)
    with pytest.raises(ValidationError):
        demo_engine().search(query)


@pytest.mark.parametrize("arguments", [
    {"top_k": 0}, {"top_k": -1}, {"filters": {"min_rating": 11}},
    {"filters": {"year_from": 2015, "year_to": 1999}},
    {"filters": {"original_language": "RU"}}, {"filters": {"unexpected": True}},
])
def test_invalid_options(arguments: dict) -> None:
    with pytest.raises(ValidationError):
        SearchRequest(query="космос", **arguments)


def test_rank_ties_and_top_k() -> None:
    search = demo_engine()
    hits = search.search("  космос  ")
    assert hits == search.search("КОСМОС")
    assert len(hits) == 2
    assert [hit.rank for hit in hits] == [1, 2]
    assert hits[0].movie_id < hits[1].movie_id
    assert hits[0].score == hits[1].score == 1
    assert all(isinstance(hit, SearchResult) for hit in hits)
    assert search.search("космос", 1) == hits[:1]
    assert search.search("космос", 51) == hits


def test_filters_and_empty_results() -> None:
    search = demo_engine()
    filters = SearchFilters(genres=["sci-fi", "animation"], year_to=2010, min_rating=8.4, original_language="en")
    assert [hit.rank for hit in search.search("космос", filters=filters)] == [1]
    assert search.search("сталкер", filters=SearchFilters(min_rating=1)) == []
    assert search.search("несуществующееслово") == []
    assert search.search("...") == []
