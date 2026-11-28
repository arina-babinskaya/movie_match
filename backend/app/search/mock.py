import re

from app.contracts import SearchFilters, SearchRequest, SearchResult
from app.search.engine import CatalogSnapshot, matches_filters


def words(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", text.casefold()))


class MockSearchEngine:
    def __init__(self, catalog: CatalogSnapshot) -> None:
        self.index = tuple(
            (movie, words(" ".join((movie.title, movie.original_title or "", movie.overview or "", *movie.genres))))
            for movie in catalog.movies
        )

    def search(
        self, query: str, top_k: int = 10, filters: SearchFilters | None = None
    ) -> list[SearchResult]:
        request = SearchRequest(query=query, top_k=top_k, filters=filters or SearchFilters())
        query_words = words(request.query)
        if not query_words:
            return []
        hits = [
            (movie.id, len(query_words & tokens) / len(query_words))
            for movie, tokens in self.index
            if query_words & tokens and matches_filters(movie, request.filters)
        ]
        hits.sort(key=lambda hit: (-hit[1], hit[0]))
        return [
            SearchResult(movie_id=movie_id, score=score, rank=rank)
            for rank, (movie_id, score) in enumerate(hits[:request.top_k], start=1)
        ]
