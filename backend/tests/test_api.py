import os
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.config import Settings
from app.catalog.parquet import CATALOG_FILE, PreparedMovie
from app.contracts import Genre, Movie, SearchFilters, SearchRequest
from app.db.models import MovieRow
from app.db.repositories import CatalogRepository, VisitorRepository
from app.db.seed import ImportStats, import_catalog, read_catalog, seed_demo
from app.main import create_app
from app.search.mock import MockSearchEngine
from app.services import catalog_snapshot

BACKEND = Path(__file__).parents[1]


@pytest.fixture(scope="session")
def database_url():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to run the PostgreSQL integration tests")
    if not make_url(url).database.endswith("_test"):
        pytest.fail("Use a dedicated database with a name ending in _test")
    with pytest.MonkeyPatch.context() as env:
        env.setenv("DATABASE_URL", url)
        config = Config(str(BACKEND / "alembic.ini"))
        command.upgrade(config, "head")
        command.downgrade(config, "base")
        command.upgrade(config, "head")
        command.check(config)
        engine = create_engine(Settings().sqlalchemy_url())
        try:
            with Session(engine) as db, db.begin():
                seed_demo(db)
                seed_demo(db)
            yield url
        finally:
            engine.dispose()


@pytest.fixture
def client(database_url):
    with TestClient(create_app(Settings(database_url=database_url, catalog_mode="demo"))) as client:
        yield client


def test_catalog_search_health_and_validation(client):
    assert client.get("/health").json() == {"status": "ok"}
    genres = client.get("/api/v1/genres").json()
    assert any(genre["slug"] == "sci-fi" for genre in genres)
    response = client.post("/api/v1/search", json={"query": " космос ", "top_k": 1})
    assert response.status_code == 200
    assert "HttpOnly" in response.headers["set-cookie"]
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["query"] == "космос" and data["algorithm"] == "mock"
    match, = data["results"]
    assert match["rank"] == 1
    assert match["movie_id"] == match["movie"]["id"]
    detail = client.get(f'/api/v1/movies/{match["movie_id"]}').json()
    movie_theme = detail.pop("theme")
    assert movie_theme["strategy"] == "first_genre"
    assert "genre_count" not in movie_theme and "total_results" not in movie_theme
    assert detail == match["movie"]
    assert client.get(f"/api/v1/movies/{uuid4()}").status_code == 404
    assert client.get("/api/v1/movies/bad").status_code == 422
    assert client.post("/api/v1/search", json={"query": " "}).json()["error"]["code"] == "validation_error"
    assert client.post("/api/v1/search", json={"query": "неттакогослова"}).json()["results"] == []
    assert [item["result_count"] for item in client.get("/api/v1/history").json()] == [0, 1]


def test_isolated_favorites_and_history(client, database_url):
    path = "/api/v1"
    with TestClient(create_app(Settings(database_url=database_url, catalog_mode="demo"))) as visitor:
        assert visitor.post(f"{path}/session").status_code == 204
        response = client.post(f"{path}/search", json={"query": "космос"})
        movie_id = response.json()["results"][0]["movie_id"]
        assert visitor.get(f"{path}/history").json() == []
        for _ in range(2):
            assert client.post(f"{path}/favorites", json={"movie_id": movie_id}).status_code == 204
        assert client.post(f"{path}/favorites", json={"movie_id": str(uuid4())}).status_code == 404
        assert [movie["id"] for movie in client.get(f"{path}/favorites").json()] == [movie_id]
        assert visitor.get(f"{path}/favorites").json() == []
        assert visitor.delete(f"{path}/favorites/{movie_id}").status_code == 204
        assert visitor.delete(f"{path}/history").status_code == 204
        assert len(client.get(f"{path}/history").json()) == 1
        assert len(client.get(f"{path}/favorites").json()) == 1
        assert client.delete(f"{path}/favorites/{movie_id}").status_code == 204
        assert client.delete(f"{path}/history").status_code == 204
        assert client.get(f"{path}/history").json() == client.get(f"{path}/favorites").json() == []


def test_request_limits_and_production_cookie(database_url):
    app = create_app(Settings(database_url=database_url, environment="production", catalog_mode="demo", search_rate_limit=2,
                              frontend_origins="https://movies.example"))
    with TestClient(app, base_url="https://movies.example") as client:
        response = client.post("/api/v1/session")
        assert "Secure" in response.headers["set-cookie"]
        assert "SameSite=lax" in response.headers["set-cookie"]
        preflight = client.options("/api/v1/search", headers={
            "Origin": "https://movies.example", "Access-Control-Request-Method": "POST"
        })
        assert preflight.headers["access-control-allow-origin"] == "https://movies.example"
        assert client.post("/api/v1/search", content=b"x" * 16385).status_code == 413
        assert client.post("/api/v1/search", json={"query": "космос"}).status_code == 200
        limited = client.post("/api/v1/search", json={"query": "космос"})
        assert limited.status_code == 429 and limited.headers["retry-after"] == "60"
        with app.state.sessions() as db:
            assert db.execute(text("SELECT count(*) FROM movies")).scalar_one() == 6


def test_expired_session_cannot_read_or_change_old_state(client):
    from datetime import UTC, datetime, timedelta
    from hashlib import sha256

    from app.api.routes import COOKIE
    from app.db.models import AnonymousSession

    path = "/api/v1"
    assert client.post(f"{path}/search", json={"query": "космос"}).status_code == 200
    old_token = client.cookies.get(COOKIE)
    with client.app.state.sessions.begin() as db:
        row = db.get(AnonymousSession, sha256(old_token.encode()).hexdigest())
        row.created_at = datetime.now(UTC) - timedelta(days=31)
    assert client.get(f"{path}/history").json() == []
    assert client.post(f"{path}/session").status_code == 204
    assert client.cookies.get(COOKIE) != old_token


def build_unavailable_engine(snapshot):
    from app.search.engine import SearchUnavailable

    assert snapshot.revision and len(snapshot.movies) == 6

    class UnavailableEngine:
        def search(self, query, top_k=10, filters=None):
            raise SearchUnavailable("An internal detail")

    return UnavailableEngine()


def test_external_search_factory_and_error_response(database_url):
    settings = Settings(database_url=database_url, catalog_mode="demo", search_engine=f"{__name__}:build_unavailable_engine")
    with TestClient(create_app(settings)) as client:
        response = client.post("/api/v1/search", json={"query": "космос"})
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "unavailable"
        assert "An internal detail" not in response.text
        assert client.get("/api/v1/history").json() == []
        filtered = client.post("/api/v1/search", json={"query": "Interstellar", "filters": {"year_to": 2000}})
        assert filtered.status_code == 503
        exact = client.post("/api/v1/search", json={"query": "  INTERSTELLAR  "})
        assert exact.status_code == 200
        assert exact.json()["algorithm"] == "exact_title"
        assert exact.json()["results"][0]["match_type"] == "exact_title"
        assert exact.json()["theme"]["total_results"] == 1
        assert client.get("/api/v1/history").json()[0]["result_count"] == 1


def test_missing_e5_index_leaves_title_lookup_available(database_url, tmp_path):
    pytest.importorskip("numpy")
    settings = Settings(database_url=database_url, catalog_mode="demo", search_engine="semantic",
                        semantic_index_dir=tmp_path)
    with TestClient(create_app(settings)) as client:
        exact = client.post("/api/v1/search", json={"query": "Interstellar"})
        assert exact.status_code == 200
        assert exact.json()["algorithm"] == "exact_title"
        assert exact.json()["results"][0]["movie"]["external_id"] == "demo:interstellar"
        assert client.post("/api/v1/search", json={"query": "Space travel"}).status_code == 503


def film(external_id="tmdb:157336", **changes):
    movie = dict(id=uuid4(), external_id=external_id, title="Interstellar", original_title=None,
                 overview="A crew travels through space.", genres=["sci-fi"], release_year=2014,
                 rating=8.4, poster_url="https://image.tmdb.org/t/p/w500/example.jpg", original_language="en")
    return Movie.model_validate(movie | changes)


def write_parquet(path, rows):
    pa = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")
    pq.write_table(pa.Table.from_pylist(rows), path)


def test_rejects_missing_and_duplicate_catalog(tmp_path):
    with pytest.raises(ValueError, match="preprocess_movies"):
        read_catalog(tmp_path, "full")
    movie = film().model_dump(mode="json") | {
        "genre_names": ["Science Fiction"], "backdrop_url": None, "imdb_id": "tt0816692",
    }
    path = tmp_path / CATALOG_FILE
    write_parquet(path, [movie, movie])
    with pytest.raises(ValueError, match="duplicated movie identifiers"):
        read_catalog(tmp_path, "full")
    write_parquet(path, [movie, movie | {"id": str(uuid4()), "external_id": "tmdb:1", "title": ""}])
    movies, genres = read_catalog(tmp_path, "full")
    assert len(movies) == 1 and movies[0].external_id == "tmdb:157336" and movies[0].imdb_id == "tt0816692"
    assert genres[0].slug == "sci-fi" and genres[0].name == "Science Fiction"


def test_full_startup_requires_import(database_url):
    with pytest.raises(RuntimeError, match="catalog is empty.*app.db.seed"):
        with TestClient(create_app(Settings(database_url=database_url, catalog_mode="full"))):
            pytest.fail("Full mode silently started with demo records")


def test_batch_import_preserves_uuid_genres_and_visitors(database_url):
    engine = create_engine(Settings(database_url=database_url).sqlalchemy_url())
    try:
        with Session(engine) as db:
            before = film(title="Old title", genres=["drama"])
            genres = [Genre(slug=slug, name=name) for slug, name in (("sci-fi", "Фантастика"), ("drama", "Драма"))]
            assert import_catalog(db, [before], genres) == ImportStats(added=1)
            demo = catalog_snapshot(CatalogRepository(db), "demo").movies[0]
            visitors = VisitorRepository(db)
            session, token = visitors.create()
            for saved in (before, demo):
                visitors.add_favorite(session, saved.id)
            visitors.record(session, SearchRequest(query="previous search"), 1)

            incoming = film()
            new = film("tmdb:27205", title="Inception", release_year=2010, rating=8.3, overview="A dream detective.")
            assert incoming.id != before.id
            assert import_catalog(db, [incoming, new], genres) == ImportStats(added=1, updated=1)
            assert import_catalog(db, [incoming, new], genres) == ImportStats(unchanged=2)
            assert db.scalar(select(func.count()).select_from(MovieRow)) == 8
            assert visitors.identify(token) == session
            assert {movie.id for movie in visitors.favorites(session)} == {before.id, demo.id}
            assert [entry.request.query for entry in visitors.history(session)] == ["previous search"]

            catalog = CatalogRepository(db)
            snapshot = catalog_snapshot(catalog, "full")
            assert {movie.id for movie in snapshot.movies} == {before.id, new.id}
            assert next(movie for movie in snapshot.movies if movie.id == before.id).genres == ["sci-fi"]
            assert len(catalog_snapshot(catalog, "demo").movies) == 6
            assert {genre.slug for genre in catalog.genres("full")} == {"sci-fi"}
            engine_mock = MockSearchEngine(snapshot)
            [hit] = engine_mock.search("space travels", top_k=1, filters=SearchFilters(genres=["sci-fi"], year_from=2014, min_rating=8))
            assert hit.movie_id == before.id and hit.rank == 1 and hit.score == 1
            assert [hit.movie_id for hit in engine_mock.search("detective")] == [new.id]
    finally:
        engine.dispose()


def test_import_keeps_uuid_relations_and_resolves_catalogue_genres(database_url, tmp_path):
    from hashlib import sha256
    from uuid import UUID

    from pydantic import TypeAdapter

    from app.catalog.media import cache_key
    from app.contracts import Movie, SearchRequest
    from app.db.repositories import CatalogRepository, VisitorRepository
    from app.search.mock import MockSearchEngine
    from app.services import SearchService, catalog_snapshot

    url = "https://image.tmdb.org/t/p/w500/fixture.jpg"
    cache = tmp_path / (cache_key(url) + ".jpg")
    cache.write_bytes(b"\xff\xd8\xfffixture")
    old_id = UUID("8fd27601-f87b-4a5c-b981-1cfbbc137001")
    common = dict(original_title=None, overview="A revenant in the fog", release_year=2014,
                  rating=8.4, poster_url=url, backdrop_url=url, original_language="en")
    movie_id = uuid4()
    rows = [
        dict(id=str(movie_id), external_id="tmdb:157336", title="Interstellar", genres=["horror", "thriller"],
             genre_names=["Horror", "Thriller"], imdb_id="tt0816692",
             release_date="2014-11-05", tmdb_vote_count=2000, cast=["An Actor"], runtime=169, **common),
        dict(id=str(uuid4()), external_id="tmdb:77", title="The Fog", genres=["horror", "mystery"],
             genre_names=["Horror", "Mystery"], imdb_id=None, **common),
    ]
    write_parquet(tmp_path / CATALOG_FILE, rows)
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            visitors = VisitorRepository(db, tmp_path)
            session_id, _ = visitors.create()
            visitors.add_favorite(session_id, old_id)
            visitors.record(session_id, SearchRequest(query="previous"), 1)
            legacy = PreparedMovie(**film("tmdb:movie:77", title="The Fog", genres=["horror"]).model_dump(), content_type="series")
            import_catalog(db, [legacy], [Genre(slug="horror", name="Ужасы")])
            visitors.add_favorite(session_id, legacy.id)
            before = catalog_snapshot(CatalogRepository(db), "full").revision
            movies, genres = read_catalog(tmp_path, "full")
            assert import_catalog(db, movies, genres) == ImportStats(added=1, updated=1)
            assert import_catalog(db, movies, genres) == ImportStats(unchanged=2)
            repository = CatalogRepository(db, tmp_path)
            snapshot = catalog_snapshot(repository, "full")
            assert before != snapshot.revision
            assert snapshot.revision == sha256(TypeAdapter(list[Movie]).dump_json(list(snapshot.movies))).hexdigest()
            assert all(type(item) is Movie for item in snapshot.movies)
            assert len(snapshot.movies) == 2
            assert {movie.id for movie in snapshot.movies} == {movie_id, legacy.id}
            assert len(catalog_snapshot(repository, "demo").movies) == 6
            assert visitors.history(session_id)[0].request.query == "previous"
            assert repository.details(movie_id).details.cast == ["An Actor"]
            favorites = {favorite.id: favorite for favorite in visitors.favorites(session_id)}
            assert favorites[old_id].external_id == "demo:interstellar"
            assert favorites[legacy.id].external_id == "tmdb:77"
            assert next(movie.genres for movie in snapshot.movies if movie.id == movie_id) == ["horror", "thriller"]
            response = SearchService(MockSearchEngine(snapshot), "mock").search(
                SearchRequest(query="revenant"), repository
            )
            assert len(response.results) == 2
            assert response.theme.theme_id == "horror"
            assert response.results[0].movie.cached_backdrop_url == "/media/" + cache.name
            assert {hit.movie.content_type for hit in response.results} == {"movie", "series"}
            assert all(hit.movie_id == hit.movie.id for hit in response.results)
            assert seed_demo(db) == ImportStats(unchanged=6)
            assert len(catalog_snapshot(repository, "demo").movies) == 6
            canonical = film("tmdb:77", title="Updated Fog", genres=["horror", "mystery"])
            assert import_catalog(db, [canonical], []) == ImportStats(updated=1)
            [updated] = repository.movies([legacy.id])
            assert updated.title == "Updated Fog" and updated.content_type == "series" and updated.cached_backdrop_url
            db.rollback()
    finally:
        engine.dispose()

    with TestClient(create_app(Settings(database_url=database_url, catalog_mode="demo", image_cache_dir=tmp_path))) as visitor:
        assert visitor.get(f"/media/{cache.name}").content == cache.read_bytes()
        assert visitor.get("/media/not-a-cache-key.jpg").status_code == 404


def test_semantic_mode_uses_one_factory_and_hydrates_ranked_ids(database_url, tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace

    from app.contracts import SearchResult

    settings = Settings(database_url=database_url, catalog_mode="demo", search_engine="semantic",
                        semantic_index_dir=tmp_path, semantic_device="cpu")
    started = []

    def build(snapshot, *, settings):
        started.append(settings)
        movie_id = next(movie.id for movie in snapshot.movies if movie.external_id == "demo:interstellar")

        class EncoderSearch:
            def search(self, query, top_k, filters):
                assert query == "от самого края галактики" and top_k == 1 and filters.genres == ["sci-fi"]
                return [SearchResult(movie_id=movie_id, score=0.73, rank=1)]

        return EncoderSearch()

    monkeypatch.setitem(sys.modules, "app.search.semantic", SimpleNamespace(build_search_engine=build))
    body = {"query": "от самого края галактики", "top_k": 1, "filters": {"genres": ["sci-fi"]}}
    with TestClient(create_app(settings)) as client:
        for _ in range(2):
            response = client.post("/api/v1/search", json=body)
            assert response.status_code == 200
            result = response.json()
            assert result["algorithm"] == "semantic"
            assert result["results"][0]["movie"]["external_id"] == "demo:interstellar"
            assert result["results"][0]["score"] == 0.73
        assert len(client.get("/api/v1/history").json()) == 2
    assert started == [settings]


def test_title_lookup_job_and_expanded_movie_endpoint(database_url):
    from sqlalchemy import select
    from app.catalog.parquet import PreparedMovie
    from app.contracts import MovieMetadata

    settings = Settings(database_url=database_url, catalog_mode="demo", search_top_k=15)
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            repository = CatalogRepository(db)
            snapshot = catalog_snapshot(repository, "demo")
            interstellar = next(movie for movie in snapshot.movies if movie.original_title == "Interstellar")
            assert repository.exact_title_ids(" ＩＮＴＥＲＳＴＥＬＬＡＲ! ", "demo") == [interstellar.id]
            assert repository.exact_title_ids("movies like Interstellar", "demo") == []
            richer = PreparedMovie(**interstellar.model_dump(), details=MovieMetadata(
                runtime=169, vote_count=32000, cast=["Matthew McConaughey"], directors=["Christopher Nolan"],
            ))
            assert import_catalog(db, [richer], []).updated == 1
            assert import_catalog(db, [richer], []).unchanged == 1
            assert repository.details(interstellar.id).details.cast == ["Matthew McConaughey"]
            assert catalog_snapshot(repository, "demo").revision == snapshot.revision
            db.rollback()

        with TestClient(create_app(settings)) as app_client:
            data = app_client.post("/api/v1/search", json={"query": "  INTERSTELLAR. "}).json()
            first = data["results"][0]
            assert first["movie_id"] == str(interstellar.id) and first["match_type"] == "exact_title"
            assert sum(hit["movie_id"] == str(interstellar.id) for hit in data["results"]) == 1
            history = app_client.get("/api/v1/history").json()[0]
            assert history["request"]["top_k"] is None
            assert history["result_count"] == len(data["results"])
            absent = app_client.post("/api/v1/search", json={"query": "Interstellar", "filters": {"year_to": 2000}}).json()
            assert all(hit["movie_id"] != str(interstellar.id) for hit in absent["results"])
            old = app_client.get(f"/api/v1/movies/{interstellar.id}").json()
            assert "details" not in old and "poster_url" in old and "backdrop_url" in old
        with Session(engine) as db:
            assert db.scalar(select(MovieRow.id).where(MovieRow.id == interstellar.id)) == interstellar.id
    finally:
        engine.dispose()


def test_sql_title_lookup_preserves_all_editions_and_catalog_scope(database_url):
    first = film("tmdb:101", title="Spider–Man", release_year=2002)
    second = film("tmdb:102", title="Spider Man", release_year=2012)
    translated = film("tmdb:103", title="Different title", original_title="Spider Man", release_year=2020)
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            import_catalog(db, [first, second, translated], [Genre(slug="sci-fi", name="Science Fiction")])
            repo = CatalogRepository(db)
            assert repo.exact_title_ids("  SPIDER  MAN! ", "full") == [second.id, first.id, translated.id]
            assert repo.exact_title_ids("movies like Spider Man", "full") == []
            assert repo.exact_title_ids("Spider Man", "demo") == []
            visitor = VisitorRepository(db)
            session, _ = visitor.create()
            visitor.record(session, SearchRequest(query="Spider Man"), 53)
            assert visitor.history(session)[0].result_count == 53
            db.rollback()
    finally:
        engine.dispose()


def test_large_result_hydration_uses_one_postgres_array(database_url):
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            repository = CatalogRepository(db)
            existing = repository.exact_title_ids("Interstellar", "demo")[0]
            result = repository.movies([existing, *(UUID(int=index) for index in range(65_536))])
            assert [movie.id for movie in result] == [existing]
    finally:
        engine.dispose()


def test_image_cache_lookup_refreshes_after_updates(tmp_path):
    from os import utime

    from app.catalog.media import cache_key, image_cache_lookup

    url = "https://image.tmdb.org/t/p/w500/example.jpg"
    assert image_cache_lookup(tmp_path)(url) is None
    revision = tmp_path.stat().st_mtime_ns
    name = cache_key(url) + ".jpg"
    (tmp_path / name).write_bytes(b"image")
    utime(tmp_path, ns=(revision, revision + 1_000_000_000))
    assert image_cache_lookup(tmp_path)(url) == "/media/" + name
    (tmp_path / name).unlink()
    utime(tmp_path, ns=(revision, revision + 2_000_000_000))
    assert image_cache_lookup(tmp_path)(url) is None


def test_short_titles_are_independent_of_stop_words_and_preserve_editions(database_url):
    from app.services import SearchService

    records = [
        film("tmdb:346364", title="It", release_year=2017, rating=7.5),
        film("tmdb:82283", title="It", release_year=1927, rating=6.5),
        film("tmdb:31232", title="Другой фильм", original_title="It!", release_year=1967, rating=8.6),
        film("tmdb:14160", title="Up"),
        film("tmdb:152601", title="Her"),
        film("tmdb:550", title="Unrelated", overview="She brings it up to her friend.", genres=[]),
    ]
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            import_catalog(db, records, [Genre(slug="sci-fi", name="Science Fiction")])
            repository = CatalogRepository(db)
            [without_genres] = repository.movies([records[-1].id])
            assert without_genres.genres == []
            search_engine = MockSearchEngine(catalog_snapshot(repository, "full"))
            search = SearchService(search_engine, "mock")
            for query, indexes in (("  Ｉｔ  ", [0, 1, 2]), ("up", [3]), ("HER", [4])):
                assert search_engine.search(query) == []
                results = search.search(SearchRequest(query=query), repository)
                assert [match.movie_id for match in results.results] == [records[i].id for i in indexes]
                assert all(match.match_type == "exact_title" for match in results.results)
                assert results.theme.total_results == len(indexes)
            filtered = search.search(SearchRequest(query="It", filters=SearchFilters(year_from=2000)), repository)
            assert [match.movie_id for match in filtered.results] == [records[0].id]
    finally:
        engine.dispose()


def test_details_backfill_preserves_catalog_and_references(database_url):
    from app.contracts import MovieMetadata
    from app.db.seed import backfill_details

    original = film("tmdb:190", title="Existing Science Film", genres=["drama", "sci-fi"])
    fallback = film("tmdb:191", title="Unclassified Film", genres=[])
    genres = [Genre(slug="drama", name="Drama"), Genre(slug="sci-fi", name="Science Fiction")]
    enriched = PreparedMovie(**original.model_dump(), genre_order=["sci-fi", "drama"], details=MovieMetadata(
        cast=["First Actor", "Second Actor"], imdb_rating=8.2, spoken_languages=["English"], budget=125000,
        release_date="2009-05-29",
    ))
    changed_input = enriched.model_copy(update={"id": uuid4(), "title": "Source changed"})
    unknown = enriched.model_copy(update={"external_id": "tmdb:192"})
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            import_catalog(db, [original, fallback], genres)
            repository = CatalogRepository(db)
            before = catalog_snapshot(repository, "full")
            visitors = VisitorRepository(db)
            session_id, _ = visitors.create()
            visitors.add_favorite(session_id, original.id)
            visitors.record(session_id, SearchRequest(query="previous"), 1)
            assert backfill_details(db, [changed_input, unknown]) == 1
            assert backfill_details(db, [changed_input, unknown]) == 0
            assert catalog_snapshot(repository, "full").revision == before.revision
            assert visitors.history(session_id)[0].request.query == "previous"
            assert visitors.favorites(session_id)[0].id == original.id

            detail = repository.details(original.id)
            assert detail.id == original.id and detail.title == original.title
            assert detail.genres == ["sci-fi", "drama"] and detail.theme.theme_id == "sci-fi"
            assert detail.details.cast == ["First Actor", "Second Actor"]
            assert detail.details.imdb_rating == 8.2
            assert detail.details.spoken_languages == ["English"]
            assert detail.details.budget == 125000
            assert repository.movies([original.id])[0].genres == ["drama", "sci-fi"]
            assert repository.details(fallback.id).details is None
            assert repository.details(fallback.id).theme.theme_id == "default"
            db.rollback()
    finally:
        engine.dispose()


def test_search_theme_priority_in_http_response(client):
    body = {"query": "A horror movie about космос"}
    query = client.post("/api/v1/search", json=body).json()
    filtered = client.post("/api/v1/search", json={**body, "filters": {"genres": ["sci-fi"]}}).json()
    empty = client.post("/api/v1/search", json={**body, "filters": {"year_from": 2190}}).json()
    assert query["results"]
    assert query["theme"]["theme_id"] == "horror" and query["theme"]["strategy"] == "explicit_query"
    assert all("sci-fi" in hit["movie"]["genres"] for hit in filtered["results"])
    assert filtered["results"] and filtered["theme"] == {
        "theme_id": "sci-fi", "detected_genre": "sci-fi", "strategy": "explicit_filter", "is_fallback": False,
        "genre_count": len(filtered["results"]), "total_results": len(filtered["results"]),
    }
    assert empty["results"] == [] and empty["theme"]["theme_id"] == "default"
