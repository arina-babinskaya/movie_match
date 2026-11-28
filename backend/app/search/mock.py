import re
from array import array
from collections import Counter
from heapq import nsmallest

from app.contracts import SearchFilters, SearchRequest, SearchResult
from app.search.engine import CatalogSnapshot, matches_filters


def words(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", text.casefold()))


class MockSearchEngine:
    def __init__(self, catalog: CatalogSnapshot) -> None:
        # Store postings compactly instead of retaining a Python set per title.
        self.postings: dict[str, array] = {}
        for position, movie in enumerate(catalog.movies):
            tokens = words(" ".join((movie.title, movie.original_title or "", movie.overview or "", *movie.genres)))
            for token in tokens:
                posting = self.postings.get(token)
                if posting is None:
                    posting = self.postings[token] = array("I")
                posting.append(position)
        self.movies = tuple(
            movie.model_copy(update={"overview": None, "poster_url": None}) for movie in catalog.movies
        )

    def search(
        self, query: str, top_k: int = 10, filters: SearchFilters | None = None
    ) -> list[SearchResult]:
        request = SearchRequest(query=query, top_k=top_k, filters=filters or SearchFilters())
        query_words = words(request.query)
        counts: Counter[int] = Counter()
        for token in query_words:
            counts.update(self.postings.get(token, ()))
        hits = (
            (self.movies[position].id, count / len(query_words))
            for position, count in counts.items()
            if matches_filters(self.movies[position], request.filters)
        )
        best = nsmallest(request.top_k, hits, key=lambda hit: (-hit[1], hit[0]))
        return [
            SearchResult(movie_id=movie_id, score=score, rank=rank)
            for rank, (movie_id, score) in enumerate(best, start=1)
        ]
