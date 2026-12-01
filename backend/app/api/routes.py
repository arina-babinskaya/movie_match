from collections.abc import Iterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api import API_PREFIX
from app.catalog.media import CACHE_NAME
from app.contracts import CatalogMovie, ErrorResponse, FavoriteRequest, Genre, Health, HistoryEntry, MovieDetails, SearchRequest, SearchResponse
from app.db.models import MovieRow
from app.db.repositories import SESSION_LIFETIME, CatalogRepository, VisitorRepository

COOKIE = "moviematch_session"
ERROR = {"model": ErrorResponse}

router = APIRouter(prefix=API_PREFIX, responses={422: ERROR, 503: ERROR})


def use_db(request: Request) -> Iterator[Session]:
    with request.app.state.sessions() as db:
        yield db


DB = Annotated[Session, Depends(use_db)]
SessionCookie = Annotated[str | None, Cookie(alias=COOKIE)]


def ensure_visitor(
    repository: VisitorRepository, token: str | None, request: Request, response: Response
) -> str:
    session_id = repository.identify(token)
    if session_id is None:
        session_id, new_token = repository.create()
        response.set_cookie(
            COOKIE, new_token, max_age=int(SESSION_LIFETIME.total_seconds()), httponly=True, secure=request.app.state.secure_cookie,
            samesite="lax", path=API_PREFIX,
        )
    return session_id


@router.get("/health", operation_id="getHealth")
def health(db: DB) -> Health:
    db.execute(text("SELECT 1"))
    return Health(status="ok")


@router.get("/media/{filename}", include_in_schema=False)
def media(filename: str, request: Request) -> FileResponse:
    directory = request.app.state.image_cache_dir
    if directory is None or not CACHE_NAME.fullmatch(filename):
        raise HTTPException(404, "Image not found")
    path = directory / filename
    if not path.is_file():
        raise HTTPException(404, "Image not found")
    return FileResponse(path, headers={"Cache-Control": "public, max-age=86400"})


@router.post("/session", status_code=204, operation_id="ensureSession")
def ensure_session(request: Request, response: Response, db: DB, token: SessionCookie = None) -> None:
    ensure_visitor(VisitorRepository(db), token, request, response)
    db.commit()


@router.post("/search", operation_id="searchMovies", responses={413: ERROR, 429: ERROR})
def search_movies(
    body: SearchRequest, request: Request, response: Response, db: DB, token: SessionCookie = None
) -> SearchResponse:
    result = request.app.state.search.search(body, CatalogRepository(db, request.app.state.image_cache_dir))
    visitors = VisitorRepository(db)
    session_id = ensure_visitor(visitors, token, request, response)
    visitors.record(session_id, body, len(result.results))
    db.commit()
    return result


@router.get("/movies/{id}", operation_id="getMovie", responses={404: ERROR}, response_model_exclude_unset=True)
def get_movie(id: UUID, request: Request, db: DB) -> MovieDetails:
    movie = CatalogRepository(db, request.app.state.image_cache_dir).details(id)
    if movie is None:
        raise HTTPException(404, "Movie not found")
    return movie


@router.get("/genres", operation_id="getGenres")
def get_genres(request: Request, db: DB) -> list[Genre]:
    return CatalogRepository(db).genres(request.app.state.catalog_mode)


@router.get("/favorites", operation_id="getFavorites")
def get_favorites(request: Request, db: DB, token: SessionCookie = None) -> list[CatalogMovie]:
    visitors = VisitorRepository(db, request.app.state.image_cache_dir)
    session_id = visitors.identify(token)
    return visitors.favorites(session_id) if session_id else []


@router.post("/favorites", status_code=204, operation_id="addFavorite", responses={404: ERROR})
def add_favorite(
    body: FavoriteRequest, request: Request, response: Response, db: DB, token: SessionCookie = None
) -> None:
    if db.get(MovieRow, body.movie_id) is None:
        raise HTTPException(404, "Movie not found")
    visitors = VisitorRepository(db)
    visitors.add_favorite(ensure_visitor(visitors, token, request, response), body.movie_id)
    db.commit()


@router.delete("/favorites/{movie_id}", status_code=204, operation_id="removeFavorite")
def remove_favorite(movie_id: UUID, db: DB, token: SessionCookie = None) -> None:
    visitors = VisitorRepository(db)
    session_id = visitors.identify(token)
    if session_id:
        visitors.remove_favorite(session_id, movie_id)
        db.commit()


@router.get("/history", operation_id="getHistory")
def get_history(db: DB, token: SessionCookie = None) -> list[HistoryEntry]:
    visitors = VisitorRepository(db)
    session_id = visitors.identify(token)
    return visitors.history(session_id) if session_id else []


@router.delete("/history", status_code=204, operation_id="clearHistory")
def clear_history(db: DB, token: SessionCookie = None) -> None:
    visitors = VisitorRepository(db)
    session_id = visitors.identify(token)
    if session_id:
        visitors.clear_history(session_id)
        db.commit()
