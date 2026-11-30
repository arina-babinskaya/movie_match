from uuid import UUID

import pytest
from pydantic import ValidationError

np = pytest.importorskip("numpy")

from app.contracts import Movie, SearchFilters
from app.nlp.transformer import EMBEDDING_DIM
from app.search.engine import SearchUnavailable, snapshot_from_movies
from app.search.semantic import SemanticSearchEngine


def film(number, genres, language="en", year=2010, rating=9):
    return Movie(id=UUID(int=number), external_id=f"tmdb:{number}", title=str(number), genres=genres,
                 original_title=None, overview=None, poster_url=None, release_year=year, rating=rating,
                 original_language=language)


class QueryEncoder:
    def __init__(self):
        self.calls = []

    def encode_queries(self, texts):
        self.calls.extend(texts)
        vector = np.zeros((1, EMBEDDING_DIM), dtype=np.float32)
        vector[0, 0] = 1
        return vector


@pytest.fixture
def search():
    movies = [film(5, ["comedy"]), film(4, ["drama"], "ru"), film(3, ["drama"]), film(2, ["drama"], year=2005)]
    matrix = np.zeros((4, EMBEDDING_DIM), np.float32)
    matrix[:, :2] = [[1, 0], [0.8, 0.6], [0.8, -0.6], [-1, 0]]
    return SemanticSearchEngine(snapshot_from_movies(movies), [movie.id for movie in movies], matrix, QueryEncoder())


def test_cosine_top_k_ties_and_top_k_prefix(search):
    hits = search.search("space", top_k=50)
    assert [hit.movie_id.int for hit in hits] == [5, 3, 4, 2]
    assert [hit.rank for hit in hits] == [1, 2, 3, 4]
    assert [hit.score for hit in hits] == pytest.approx([1, 0.8, 0.8, -1])
    assert search.search("space", top_k=2) == hits[:2]


def test_e5_owns_its_default_limit(search):
    movies = [film(number, ["drama"], year=2010 if number <= 7 else 2020) for number in range(1, 71)]
    matrix = np.repeat(search.matrix[:1], len(movies), axis=0)
    engine = SemanticSearchEngine(snapshot_from_movies(movies), [movie.id for movie in movies], matrix, search.encoder)
    hits = engine.search("drama")
    assert len(hits) == 25
    assert engine.search("drama", top_k=70)[:25] == hits
    assert len(engine.search("drama", top_k=70)) == 70
    assert engine.search("drama", filters=SearchFilters(year_to=2010)) == hits[:7]


def test_filter_before_top_k_and_skip_inference_when_no_candidate(search):
    filters = SearchFilters(genres=["drama"], original_language="ru", year_from=2010, min_rating=8)
    assert [hit.movie_id.int for hit in search.search("space", top_k=1, filters=filters)] == [4]
    assert search.search("space", filters=SearchFilters(year_to=1900)) == []
    assert search.encoder.calls == ["space"]
    with pytest.raises(ValidationError):
        search.search("   ")


def test_rejects_invalid_encoder_output(search, monkeypatch):
    monkeypatch.setattr(search.encoder, "encode_queries", lambda texts: np.zeros((1, EMBEDDING_DIM), np.float32))
    with pytest.raises(SearchUnavailable, match="encode"):
        search.search("space")
