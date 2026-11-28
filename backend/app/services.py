from hashlib import sha256

from pydantic import TypeAdapter

from app.config import CatalogMode
from app.contracts import Movie, MovieMatch, SearchRequest, SearchResponse
from app.db.repositories import CatalogRepository
from app.search.engine import CatalogSnapshot, SearchEngine, SearchUnavailable, matches_filters
from app.themes.resolver import resolve_theme

movie_adapter = TypeAdapter(Movie)


def catalog_snapshot(catalog: CatalogRepository, mode: CatalogMode) -> CatalogSnapshot:
    digest = sha256(b"[")
    movies = []
    for movie in catalog.index_movies(mode):
        if movies:
            digest.update(b",")
        digest.update(movie_adapter.dump_json(movie))
        movies.append(movie)
    if not movies:
        raise RuntimeError(f"The {mode} catalog is empty. Apply migrations and run "
                           f"docker compose run --rm api python -m app.db.seed --catalog {mode}. "
                           "For full mode, first prepare data/processed as described in README.md.")
    digest.update(b"]")
    return CatalogSnapshot(revision=digest.hexdigest(), movies=tuple(movies))


class SearchService:
    def __init__(self, engine: SearchEngine, algorithm: str) -> None:
        self.engine = engine
        self.algorithm = algorithm

    def search(self, request: SearchRequest, catalog: CatalogRepository) -> SearchResponse:
        hits = self.engine.search(request.query, request.top_k, request.filters)
        if not hits:
            return SearchResponse(query=request.query, algorithm=self.algorithm, results=[], theme=resolve_theme([]))
        movies = {movie.id: movie for movie in catalog.movies(hit.movie_id for hit in hits)}
        if (
            len(hits) > request.top_k
            or len(movies) != len(hits)
            or hits != sorted(hits, key=lambda hit: (-hit.score, hit.movie_id))
        ):
            raise SearchUnavailable("Invalid result order or catalog revision mismatch")
        matches = []
        for rank, hit in enumerate(hits, start=1):
            movie = movies.get(hit.movie_id)
            if hit.rank != rank or movie is None or not matches_filters(movie, request.filters):
                raise SearchUnavailable("Invalid rank or catalog revision mismatch")
            matches.append(MovieMatch(**hit.model_dump(), movie=movie))
        return SearchResponse(
            query=request.query, algorithm=self.algorithm, results=matches,
            theme=resolve_theme(match.movie.genres for match in matches),
        )
