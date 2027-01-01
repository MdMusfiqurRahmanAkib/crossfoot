from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Everything that changes between machines. Read from the environment or .env."""

    model_config = SettingsConfigDict(env_prefix="XF_", env_file=".env", extra="ignore")

    database_url: str = "postgresql://crossfoot:crossfoot@localhost:5432/crossfoot"
    storage_dir: Path = Path("./storage")
    api_key: str = ""  # empty means the API is open, which is only sane on localhost
    cors_origins: str = "http://localhost:5173,http://localhost:8080"

    max_upload_mb: int = 200
    max_image_megapixels: int = 80
    max_sheet_cells: int = 2_000_000
    max_unzipped_mb: int = 600

    # Reading
    render_dpi: int = 200
    pages_per_job: int = 20
    ocr_threads: int = 2

    # Worker
    job_lease_seconds: int = 120
    job_max_attempts: int = 3
    worker_poll_seconds: float = 0.5

    # Extraction. A value is published only when the ranker is at least this sure of it.
    accept_threshold: float = 0.50
    review_threshold: float = 0.80

    # "off" never calls a model, "assist" calls it only for records that are
    # incomplete, uncertain or do not add up, "always" calls it for every record.
    llm_mode: Literal["off", "assist", "always"] = "assist"
    llm_provider: Literal["anthropic", "openai"] = "anthropic"
    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_model: str = ""
    llm_timeout_seconds: float = 60
    llm_max_chars: int = 24_000

    amount_tolerance: float = Field(0.02, description="Rounding slack in currency units")


@lru_cache
def settings() -> Settings:
    return Settings()
