import os
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.seed import seed_demo
from app.main import create_app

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
    with TestClient(create_app(Settings(database_url=database_url))) as client:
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
    with TestClient(create_app(Settings(database_url=database_url))) as visitor:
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
    app = create_app(Settings(database_url=database_url, environment="production", search_rate_limit=2,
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
    settings = Settings(database_url=database_url, search_engine=f"{__name__}:build_unavailable_engine")
    with TestClient(create_app(settings)) as client:
        response = client.post("/api/v1/search", json={"query": "космос"})
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "unavailable"
        assert "An internal detail" not in response.text
        assert client.get("/api/v1/history").json() == []


def test_import_keeps_uuid_relations_and_resolves_catalogue_genres(database_url, tmp_path):
    from hashlib import sha256
    from uuid import UUID

    from pydantic import TypeAdapter

    from app.catalog.import_db import import_catalog
    from app.catalog.media import cache_key
    from app.catalog.prepare import PreparedMovie, stable_uuid
    from app.contracts import Movie, SearchRequest
    from app.db.repositories import CatalogRepository, VisitorRepository
    from app.search.mock import MockSearchEngine
    from app.services import SearchService, catalog_snapshot

    url = "https://image.tmdb.org/t/p/w500/fixture.jpg"
    cache = tmp_path / (cache_key(url) + ".jpg")
    cache.write_bytes(b"\xff\xd8\xfffixture")
    path = tmp_path / "catalogue.jsonl"
    old_id = UUID("8fd27601-f87b-4a5c-b981-1cfbbc137001")
    identity = "tmdb:movie:157336"
    common = dict(original_title=None, overview="A revenant in the fog", release_year=2014,
                  rating=8.4, poster_url=url, backdrop_url=url, original_language="en")
    items = [
        PreparedMovie(id=stable_uuid(identity), external_id=identity, title="Interstellar",
                      genres=["horror", "thriller"], imdb_id="tt0816692", content_type="movie", **common),
        PreparedMovie(id=stable_uuid("tmdb:movie:77"), external_id="tmdb:movie:77", title="The Fog",
                      genres=["horror", "mystery"], content_type="series", **common),
    ]
    path.write_text("\n".join(item.model_dump_json() for item in items), encoding="utf-8")
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            visitors = VisitorRepository(db, tmp_path)
            session_id, _ = visitors.create()
            visitors.add_favorite(session_id, old_id)
            visitors.record(session_id, SearchRequest(query="previous"), 1)
            before = catalog_snapshot(CatalogRepository(db)).revision
            assert import_catalog(db, path) == import_catalog(db, path) == 2
            repository = CatalogRepository(db, tmp_path)
            snapshot = catalog_snapshot(repository)
            assert before != snapshot.revision
            assert snapshot.revision == sha256(TypeAdapter(list[Movie]).dump_json(list(snapshot.movies))).hexdigest()
            assert all(type(item) is Movie for item in snapshot.movies)
            assert len(snapshot.movies) == 7
            assert visitors.history(session_id)[0].request.query == "previous"
            favorite, = visitors.favorites(session_id)
            assert favorite.id == old_id and favorite.external_id == identity
            assert favorite.genres == ["horror", "thriller"]
            response = SearchService(MockSearchEngine(snapshot), "mock").search(
                SearchRequest(query="revenant"), repository
            )
            assert len(response.results) == 2
            assert response.theme.theme_id == "horror"
            assert response.results[0].movie.cached_backdrop_url == "/media/" + cache.name
            assert {hit.movie.content_type for hit in response.results} == {"movie", "series"}
            assert all(hit.movie_id == hit.movie.id for hit in response.results)
            db.rollback()
    finally:
        engine.dispose()

    with TestClient(create_app(Settings(database_url=database_url, image_cache_dir=tmp_path))) as visitor:
        assert visitor.get(f"/media/{cache.name}").content == cache.read_bytes()
        assert visitor.get("/media/not-a-cache-key.jpg").status_code == 404
