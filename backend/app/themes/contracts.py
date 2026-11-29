from enum import StrEnum

from pydantic import BaseModel, Field


class GenreTheme(StrEnum):
    DEFAULT = "default"
    HORROR = "horror"
    ANIMATION = "animation"
    FAMILY = "family"
    SCI_FI = "sci-fi"
    FANTASY = "fantasy"
    ROMANCE = "romance"
    COMEDY = "comedy"
    ACTION = "action"
    NOIR = "noir"
    SPORT = "sport"
    DRAMA = "drama"
    DOCUMENTARY = "documentary"
    HISTORICAL = "historical"
    MUSIC = "music"
    ADVENTURE = "adventure"
    WESTERN = "western"
    WAR = "war"


class ThemeDecision(BaseModel):
    theme_id: GenreTheme
    detected_genre: str | None
    strategy: str
    is_fallback: bool
    genre_count: int | None = Field(default=None, ge=0)
    total_results: int | None = Field(default=None, ge=0)
