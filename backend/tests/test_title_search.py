from uuid import UUID

import pytest

from app.catalog.parquet import details_from_row
from app.catalog.titles import title_key
from app.contracts import CatalogMovie, SearchFilters, SearchRequest, SearchResult
from app.services import SearchService


@pytest.mark.parametrize(("value", "expected"), [
    (" InterSTELLAR ", "interstellar"), ("Ｓｐｉｄｅｒ  —  Man!", "spider man"),
    ("O’ Brother", "o brother"), ("Ocean’s  Eleven", "oceans eleven"),
    ("AME\u0301LIE", "amélie"), ("  ...  ", None), ("C++", "c++"),
])
def test_normalized_title_key(value, expected):
    assert title_key(value) == expected


def movie(number, title, genres=None, year=2014, original=None):
    return CatalogMovie(
        id=UUID(int=number), external_id=f"tmdb:{number}", title=title,
        original_title=original, overview=None, genres=genres or ["sci-fi"],
        release_year=year, rating=8, poster_url=None, original_language="en",
    )


class FilmRepository:
    def __init__(self, movies):
        self.records = {film.id: film for film in movies}

    def exact_title_ids(self, query, mode):
        key = title_key(query)
        return [film.id for film in self.records.values()
                if key and key in (title_key(film.title), title_key(film.original_title))]

    def movies(self, ids):
        return [self.records[id] for id in ids]


class Engine:
    def __init__(self, hits):
        self.hits = hits

    def search(self, query, top_k, filters):
        self.last = query, top_k, filters
        return [SearchResult(movie_id=film.id, score=1 - rank / 100, rank=rank)
                for rank, film in enumerate(self.hits[:top_k], start=1)]


@pytest.mark.parametrize("size", [0, 1, 3, 4, 7, 10, 15, 25, 30, 70])
def test_description_preserves_semantic_size_order_and_scores(size):
    movies = [movie(i + 1, f"Movie {i + 1}") for i in range(size)]
    engine = Engine(movies)
    response = SearchService(engine, "semantic").search(
        SearchRequest(query="movies like Movie 1"), FilmRepository(movies),
    )
    assert engine.last[1] is None and len(response.results) == size
    assert [hit.movie_id for hit in response.results] == [film.id for film in movies]
    assert [hit.score for hit in response.results] == [1 - rank / 100 for rank in range(1, size + 1)]
    assert response.theme.total_results == size
    assert all(hit.match_type == "semantic" for hit in response.results)


def test_exact_title_plus_semantic_and_final_theme():
    original = movie(1, "Foreign title", ["drama"], original="Interstellar")
    related = [movie(i + 2, f"Related film {i}") for i in range(25)]
    response = SearchService(Engine(related), "semantic").search(
        SearchRequest(query="  INTERSTELLAR! "), FilmRepository([original, *related]),
    )
    assert len(response.results) == 26
    assert [hit.movie_id for hit in response.results] == [original.id, *(film.id for film in related)]
    assert response.results[0].match_type == "exact_title"
    assert response.theme.theme_id == "sci-fi"
    assert response.theme.total_results == 26 and response.theme.genre_count == 25


def test_exact_title_is_counted_by_genres_and_title_words_are_not_a_signal():
    original = movie(1, "Horror", ["drama"])
    related = [movie(2, "Related", ["action"]), movie(3, "Also related", ["drama"])]
    response = SearchService(Engine(related), "semantic").search(
        SearchRequest(query="Horror"), FilmRepository([original, *related]),
    )
    assert [hit.movie_id for hit in response.results] == [original.id, *(film.id for film in related)]
    assert response.theme.theme_id == "drama"
    assert response.theme.genre_count == 2 and response.theme.strategy == "dominant_genre"


def test_multiple_exact_matches_deduplicate_and_obey_filters():
    newer = movie(1, "Interstellar", year=2014)
    older = movie(2, "interstellar", year=1914)
    related = movie(3, "Portal")
    repository = FilmRepository([newer, older, related])
    service = SearchService(Engine([related, newer, newer]), "semantic")

    full = service.search(SearchRequest(query="Interstellar"), repository)
    assert [hit.movie_id for hit in full.results] == [newer.id, older.id, related.id]
    assert full.results[0].score == .98 and full.results[0].match_type == "exact_title"
    assert [hit.rank for hit in full.results] == [1, 2, 3]

    filtered = service.search(SearchRequest(query=" Interstellar ", filters=SearchFilters(year_from=2000)), repository)
    assert [hit.movie_id for hit in filtered.results] == [newer.id, related.id]


def test_metadata_projection_keeps_absence_and_vote_count_zero():
    assert details_from_row({}) is None
    details = details_from_row({"release_date": "2014-11-05", "tmdb_vote_count": 0,
                               "cast": ["Matthew McConaughey"], "runtime": 169})
    assert details.model_dump(mode="json", exclude_defaults=True) == {
        "release_date": "2014-11-05", "vote_count": 0, "cast": ["Matthew McConaughey"], "runtime": 169,
    }


def test_original_genre_order_and_optional_detail_fields():
    from app.catalog.parquet import source_genre_order

    assert source_genre_order({
        "genre_names_original": ["Action", "Science Fiction", "Adventure", "Action"],
        "genres": ["action", "adventure", "sci-fi"],
    }) == ["action", "sci-fi", "adventure"]
    assert source_genre_order({
        "genre_names_original": ["科幻", "Drama"], "genres": ["drama", "genre-example"],
        "genre_names": ["Drama", "科幻"],
    }) == ["genre-example", "drama"]
    assert source_genre_order({"genres": ["sci-fi"]}) == []
    assert details_from_row({"cast": [], "budget": 0, "revenue": 0}) is None
    assert details_from_row({
        "cast": ["Tom Hanks", "Tim Allen"], "spoken_languages": ["English", "French"],
        "budget": 1200, "revenue": 0, "imdb_rating": 8.3, "imdb_vote_count": 230,
        "keywords": ["toys"], "status": "Released", "homepage": "https://example.com",
    }).model_dump(exclude_defaults=True) == {
        "cast": ["Tom Hanks", "Tim Allen"], "spoken_languages": ["English", "French"],
        "budget": 1200, "imdb_rating": 8.3, "imdb_vote_count": 230, "keywords": ["toys"],
        "status": "Released", "homepage": "https://example.com",
    }
