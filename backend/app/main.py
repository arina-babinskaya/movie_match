import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from time import perf_counter

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse, JSONResponse
from starlette.staticfiles import StaticFiles

from app.api.limits import SearchLimits, error_response
from app.api.routes import DB, ERROR, router
from app.catalog.media import CACHE_NAME
from app.config import Settings
from app.contracts import Health
from app.db.repositories import CatalogRepository
from app.search.engine import SearchUnavailable, load_factory
from app.services import SearchService, catalog_snapshot

logger = logging.getLogger("uvicorn.error")


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(config.sqlalchemy_url(), pool_pre_ping=True)
        try:
            name = config.search_engine or ("mock" if config.catalog_mode == "demo" else "semantic")

            def create_search() -> SearchService:
                started = perf_counter()
                with Session(engine) as db:
                    snapshot = catalog_snapshot(CatalogRepository(db), config.catalog_mode)
                loaded = perf_counter()
                search = SearchService(load_factory(name, config)(snapshot), name, config.catalog_mode)
                logger.info("Catalog %s: %d movies, snapshot %.2fs, %s index %.2fs", config.catalog_mode,
                            len(snapshot.movies), loaded - started, name, perf_counter() - loaded)
                return search

            app.state.search = await run_in_threadpool(create_search)
            app.state.sessions = sessionmaker(engine)
            yield
        finally:
            engine.dispose()

    app = FastAPI(title="MovieMatch", version="1.0.0", lifespan=lifespan)
    app.state.image_cache_dir = config.image_cache_dir
    app.state.secure_cookie = config.environment == "production"
    app.state.catalog_mode = config.catalog_mode
    app.state.search_top_k = config.search_top_k
    app.include_router(router)
    app.add_middleware(SearchLimits, requests_per_minute=config.search_rate_limit)
    origins = [origin.strip() for origin in config.frontend_origins.split(",") if origin.strip()]
    if origins:
        app.add_middleware(
            CORSMiddleware, allow_origins=origins, allow_credentials=True,
            allow_methods=["GET", "POST", "DELETE"], allow_headers=["Content-Type"],
        )

    @app.middleware("http")
    async def private_api(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        if request.url.path.startswith("/api/v1/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/health", operation_id="getHealth", responses={503: ERROR})
    def health(db: DB) -> Health:
        db.execute(text("SELECT 1"))
        return Health(status="ok")

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        return error_response(422, "validation_error", "Check the request fields and limits")

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        return error_response(exc.status_code, code, str(exc.detail), exc.headers)

    @app.exception_handler(SearchUnavailable)
    @app.exception_handler(SQLAlchemyError)
    async def unavailable(request: Request, exc: Exception) -> JSONResponse:
        logger.error("Dependency unavailable (%s)", type(exc).__name__)
        return error_response(503, "unavailable", "Service temporarily unavailable")

    @app.get("/media/{filename}", include_in_schema=False)
    def media(filename: str) -> FileResponse:
        directory = config.image_cache_dir
        if directory is None or not CACHE_NAME.fullmatch(filename):
            raise HTTPException(404, "Image not found")
        path = directory / filename
        if not path.is_file():
            raise HTTPException(404, "Image not found")
        return FileResponse(path, headers={"Cache-Control": "public, max-age=86400"})

    if config.static_dir:
        app.mount("/", StaticFiles(directory=config.static_dir, html=True), name="frontend")

    return app


app = create_app()
