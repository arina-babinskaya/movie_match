import re
from array import array
from collections import Counter
from heapq import nsmallest

from app.contracts import SearchFilters, SearchRequest, SearchResult
from app.search.engine import CatalogSnapshot, matches_filters


# The demo engine matches isolated words. Common function words add matches
# without a meaningful connection to the query. Titles are looked up separately.
STOP_WORDS = frozenset("""
    a an and are as at be been being but by can could did do does for from had
    has have he her hers him his how i if in into is it its me my of on or our
    ours she so than that the their them then there these they this those to up
    us was we were what when where which who will with would you your yours about
""".split())


def words(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", text.casefold())) - STOP_WORDS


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
        self, query: str, top_k: int | None = None, filters: SearchFilters | None = None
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

        def sort_key(hit):
            return -hit[1], hit[0]

        best = sorted(hits, key=sort_key) if request.top_k is None else nsmallest(request.top_k, hits, key=sort_key)
        return [
            SearchResult(movie_id=movie_id, score=score, rank=rank)
            for rank, (movie_id, score) in enumerate(best, start=1)
        ]
