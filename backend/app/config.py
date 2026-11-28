from pathlib import Path
from typing import Literal

from pydantic import Field

from pydantic_settings import BaseSettings, SettingsConfigDict

type CatalogMode = Literal["full", "demo"]

CATALOG_PREFIXES: dict[CatalogMode, str] = {"full": "tmdb:", "demo": "demo:"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: Literal["development", "production"] = "development"
    database_url: str | None = None
    frontend_origins: str = ""
    search_engine: str = "mock"
    catalog_mode: CatalogMode = "full"
    search_rate_limit: int = Field(default=30, ge=1, le=1000)
    static_dir: Path | None = None
    image_cache_dir: Path | None = None

    def sqlalchemy_url(self) -> str:
        url = self.database_url
        if not url:
            if self.environment == "production":
                raise ValueError("DATABASE_URL is required in production")
            url = "postgresql+psycopg://moviematch:moviematch@localhost:5432/moviematch"
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                return url.replace(prefix, "postgresql+psycopg://", 1)
        return url
