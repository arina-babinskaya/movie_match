from pathlib import Path
from typing import Literal

from pydantic import Field

from pydantic_settings import BaseSettings, SettingsConfigDict

type CatalogMode = Literal["full", "demo"]

CATALOG_PREFIXES: dict[CatalogMode, str] = {"full": "tmdb:", "demo": "demo:"}
DEFAULT_SEARCH_TOP_K = 25
MAX_SEARCH_TOP_K = 50
E5_MODEL = "intfloat/multilingual-e5-small"
E5_REVISION = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
E5_INDEX_DIR = Path(__file__).resolve().parents[2] / "data" / "nlp" / "e5"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: Literal["development", "production"] = "development"
    database_url: str | None = None
    frontend_origins: str = ""
    search_engine: str | None = None
    catalog_mode: CatalogMode = "full"
    search_top_k: int = Field(default=DEFAULT_SEARCH_TOP_K, ge=1, le=MAX_SEARCH_TOP_K)
    search_rate_limit: int = Field(default=30, ge=1, le=1000)
    static_dir: Path | None = None
    image_cache_dir: Path | None = None
    semantic_index_dir: Path = E5_INDEX_DIR
    semantic_model_name: str = E5_MODEL
    semantic_model_revision: str = Field(default=E5_REVISION, pattern=r"^[a-f0-9]{40}$")
    semantic_device: Literal["auto", "cpu", "cuda"] = "auto"
    semantic_batch_size: int = Field(default=32, ge=1)
    semantic_max_seq_length: int = Field(default=512, ge=8, le=512)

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
