from app.config import CatalogMode
from app.contracts import MovieMatch, SearchRequest, SearchResponse
from app.db.repositories import CatalogRepository
from app.search.engine import CatalogSnapshot, SearchEngine, SearchUnavailable, matches_filters, snapshot_from_movies
from app.themes.resolver import resolve_theme


def catalog_snapshot(catalog: CatalogRepository, mode: CatalogMode) -> CatalogSnapshot:
    snapshot = snapshot_from_movies(catalog.index_movies(mode))
    if not snapshot.movies:
        raise RuntimeError(f"The {mode} catalog is empty. Apply migrations and run "
                           f"docker compose run --rm api python -m app.db.seed --catalog {mode}. "
                           "For full mode, first prepare data/processed as described in README.md.")
    return snapshot


class SearchService:
    def __init__(self, engine: SearchEngine, algorithm: str, mode: CatalogMode = "full") -> None:
        self.engine = engine
        self.algorithm = algorithm
        self.mode = mode

    def search(self, request: SearchRequest, catalog: CatalogRepository) -> SearchResponse:
        exact_ids = catalog.exact_title_ids(request.query, self.mode)
        hits = self.engine.search(request.query, request.top_k, request.filters)
        if len(hits) > request.top_k or hits != sorted(hits, key=lambda hit: (-hit.score, hit.movie_id)):
            raise SearchUnavailable("Invalid result order from search engine")

        scores = {}
        ids = list(dict.fromkeys([*exact_ids, *(hit.movie_id for hit in hits)]))
        movies = {movie.id: movie for movie in catalog.movies(ids)} if ids else {}
        for rank, hit in enumerate(hits, start=1):
            movie = movies.get(hit.movie_id)
            if hit.rank != rank or movie is None or not matches_filters(movie, request.filters):
                raise SearchUnavailable("Invalid rank or catalog revision mismatch")
            scores.setdefault(hit.movie_id, hit.score)

        exact = set(exact_ids)
        matches = []
        for identifier in ids:
            movie = movies.get(identifier)
            if movie is None or (identifier not in scores and not matches_filters(movie, request.filters)):
                continue
            matches.append(MovieMatch(
                movie_id=identifier, movie=movie, rank=len(matches) + 1, score=scores.get(identifier, 1.0),
                match_type="exact_title" if identifier in exact else "semantic",
            ))
        return SearchResponse(
            query=request.query, algorithm=self.algorithm, results=matches,
            theme=resolve_theme(
                (match.movie.genres for match in matches), query=request.query, filters=request.filters.genres,
                exact_title=any(match.match_type == "exact_title" for match in matches),
            ),
        )
