from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from app.config import DEFAULT_SEARCH_TOP_K, MAX_SEARCH_TOP_K
from app.themes.contracts import ThemeDecision

Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=50)]
Query = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
Year = Annotated[int, Field(ge=1870, le=2200)]
Language = Annotated[str, StringConstraints(pattern=r"^[a-z]{2,3}$")]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Movie(Contract):
    id: UUID
    external_id: str = Field(min_length=3, max_length=200, pattern=r"^[^:\s]+:[^\s]+$")
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    original_title: str | None = Field(max_length=500)
    overview: str | None
    genres: list[Slug]
    release_year: Year | None
    rating: float | None = Field(ge=0, le=10)
    poster_url: str | None = Field(max_length=2048, pattern=r"^https?://[^\s]+$")
    original_language: Language | None

    @field_validator("genres")
    @classmethod
    def unique_genres(cls, genres: list[Slug]) -> list[Slug]:
        if len(genres) != len(set(genres)):
            raise ValueError("genres must be unique")
        return genres


ImageURL = Annotated[str, StringConstraints(max_length=2048, pattern=r"^https?://[^\s]+$")]
ContentType = Literal["movie", "series"]


class CatalogMovie(Movie):
    backdrop_url: ImageURL | None = None
    content_type: ContentType | None = None
    cached_poster_url: str | None = None
    cached_backdrop_url: str | None = None


class MovieMetadata(Contract):
    release_date: date | None = None
    runtime: int | None = Field(default=None, gt=0)
    vote_count: int | None = Field(default=None, ge=0)
    tagline: str | None = None
    cast: list[str] = Field(default_factory=list)
    directors: list[str] = Field(default_factory=list)
    writers: list[str] = Field(default_factory=list)
    production_countries: list[str] = Field(default_factory=list)
    production_companies: list[str] = Field(default_factory=list)
    spoken_languages: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    imdb_rating: float | None = Field(default=None, ge=0, le=10)
    imdb_vote_count: int | None = Field(default=None, ge=0)
    status: str | None = None
    budget: int | None = Field(default=None, gt=0)
    revenue: int | None = Field(default=None, gt=0)
    homepage: Annotated[str, StringConstraints(pattern=r"^https?://[^\s]+$")] | None = None


class MovieDetails(CatalogMovie):
    details: MovieMetadata | None = None
    theme: ThemeDecision | None = None


class Genre(Contract):
    slug: Slug
    name: str


class SearchFilters(Contract):
    genres: list[Slug] = Field(default_factory=list, max_length=10)
    year_from: Year | None = None
    year_to: Year | None = None
    min_rating: float | None = Field(default=None, ge=0, le=10)
    original_language: Language | None = None

    @model_validator(mode="after")
    def check_year_range(self) -> "SearchFilters":
        if self.year_from is not None and self.year_to is not None and self.year_from > self.year_to:
            raise ValueError("year_from must be less than or equal to year_to")
        return self


class SearchRequest(Contract):
    query: Query
    top_k: int = Field(default=DEFAULT_SEARCH_TOP_K, ge=1, le=MAX_SEARCH_TOP_K)
    filters: SearchFilters = Field(default_factory=SearchFilters)


class SearchResult(Contract):
    movie_id: UUID
    score: float = Field(ge=-1, le=1)
    rank: int = Field(ge=1)


class MovieMatch(SearchResult):
    movie: CatalogMovie
    match_type: Literal["exact_title", "semantic"] = "semantic"


class SearchResponse(Contract):
    query: Query
    algorithm: str
    results: list[MovieMatch]
    theme: ThemeDecision | None = None


class FavoriteRequest(Contract):
    movie_id: UUID


class HistoryEntry(Contract):
    id: UUID
    request: SearchRequest
    result_count: int
    created_at: datetime


class Health(Contract):
    status: str


class ErrorDetail(Contract):
    code: str
    message: str


class ErrorResponse(Contract):
    error: ErrorDetail
