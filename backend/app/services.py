import logging
from uuid import UUID

from app.config import CatalogMode
from app.contracts import MovieMatch, SearchRequest, SearchResponse, SearchResult
from app.db.repositories import CatalogRepository
from app.search.engine import CatalogSnapshot, SearchEngine, SearchUnavailable, matches_filters, snapshot_from_movies
from app.themes.resolver import resolve_theme

logger = logging.getLogger("uvicorn.error")


def catalog_snapshot(catalog: CatalogRepository, mode: CatalogMode) -> CatalogSnapshot:
    snapshot = snapshot_from_movies(catalog.index_movies(mode))
    if not snapshot.movies:
        raise RuntimeError(f"The {mode} catalog is empty. Apply migrations and run "
                           f"docker compose run --rm api python -m app.db.seed --catalog {mode}. "
                           "For full mode, first prepare data/processed as described in README.md.")
    return snapshot


class SearchService:
    def __init__(self, engine: SearchEngine | None, algorithm: str, mode: CatalogMode = "full") -> None:
        self.engine = engine
        self.algorithm = algorithm
        self.mode = mode

    def search(self, request: SearchRequest, catalog: CatalogRepository) -> SearchResponse:
        exact_ids = catalog.exact_title_ids(request.query, self.mode)
        algorithm = self.algorithm
        try:
            if self.engine is None:
                raise SearchUnavailable("Search engine is unavailable")
            hits = self.engine.search(request.query, request.top_k, request.filters)
            matches = self._merge_results(request, catalog, exact_ids, hits)
        except SearchUnavailable:
            if not exact_ids:
                raise
            matches = self._merge_results(request, catalog, exact_ids, [])
            if not matches:
                raise
            algorithm = "exact_title"
            logger.warning("Search engine %s unavailable. Returning %d exact title matches", self.algorithm, len(matches))

        return SearchResponse(
            query=request.query, algorithm=algorithm, results=matches,
            theme=resolve_theme(
                (match.movie.genres for match in matches), query=request.query, filters=request.filters.genres,
                exact_title=any(match.match_type == "exact_title" for match in matches),
            ),
        )

    @staticmethod
    def _merge_results(
        request: SearchRequest, catalog: CatalogRepository, exact_ids: list[UUID], hits: list[SearchResult],
    ) -> list[MovieMatch]:
        if request.top_k is not None and len(hits) > request.top_k:
            raise SearchUnavailable("Search engine exceeded requested top_k")

        scores = {}
        previous = None
        for rank, hit in enumerate(hits, start=1):
            position = (-hit.score, hit.movie_id)
            if hit.rank != rank or (previous is not None and position < previous):
                raise SearchUnavailable("Invalid result order from search engine")
            scores.setdefault(hit.movie_id, hit.score)
            previous = position

        exact = set(exact_ids)
        ids = list(dict.fromkeys([*exact_ids, *scores]))
        movies = {movie.id: movie for movie in catalog.movies(ids)} if ids else {}
        matches = []
        for identifier in ids:
            movie = movies.get(identifier)
            if movie is None or not matches_filters(movie, request.filters):
                if identifier in scores:
                    raise SearchUnavailable("Search engine catalog revision or filters mismatch")
                continue
            matches.append(MovieMatch(
                movie_id=identifier, movie=movie, rank=len(matches) + 1, score=scores.get(identifier, 1.0),
                match_type="exact_title" if identifier in exact else "semantic",
            ))
        return matches
