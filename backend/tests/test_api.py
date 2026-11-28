import os
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.config import Settings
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
    assert client.get(f'/api/v1/movies/{match["movie_id"]}').json() == match["movie"]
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


def film(external_id="tmdb:157336", **changes):
    movie = dict(id=uuid4(), external_id=external_id, title="Interstellar", original_title=None,
                 overview="A crew travels through space.", genres=["sci-fi"], release_year=2014,
                 rating=8.4, poster_url="https://image.tmdb.org/t/p/w500/example.jpg", original_language="en")
    return Movie.model_validate(movie | changes)


def test_rejects_missing_and_duplicate_catalog(tmp_path):
    with pytest.raises(ValueError, match="preprocess_movies"):
        read_catalog(tmp_path, "full")
    (tmp_path / "genres.json").write_text('[{"slug":"sci-fi","name":"Science Fiction"}]', encoding="utf-8")
    movie = film().model_dump_json()
    path = tmp_path / "movies_catalog.json"
    path.write_text(f"[{movie},{movie}]", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicated movie identifiers"):
        read_catalog(tmp_path, "full")
    path.write_text(f"[{movie}]", encoding="utf-8")
    movies, genres = read_catalog(tmp_path, "full")
    assert movies[0].external_id == "tmdb:157336" and genres[0].slug == "sci-fi"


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
