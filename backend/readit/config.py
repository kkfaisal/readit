"""Application settings, read from environment variables / .env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Core
    readit_mode: Literal["single", "profiles"] = "single"
    readit_secret_key: str = ""
    offline_mode: bool = False
    data_dir: Path = Field(default=Path("/data"), alias="READIT_DATA_DIR")
    extra_ca_dir: Path = Field(default=Path("/certs"), alias="READIT_EXTRA_CA_DIR")

    # Database / queue
    database_url: str = "postgresql+asyncpg://readit:change-me@postgres:5432/readit"
    redis_url: str = "redis://redis:6379/0"

    # Local models
    ollama_base_url: str = "http://ollama:11434"

    # Default model per task: "<provider>/<model>"
    default_model_popover: str = "ollama/llama3.2:3b"
    default_model_explain: str = "ollama/qwen2.5:7b"
    default_model_chat: str = "ollama/qwen2.5:7b"
    default_model_paper_card: str = "ollama/qwen2.5:7b"
    default_model_vision: str = "ollama/llava:7b"
    default_model_embed: str = "ollama/nomic-embed-text"

    # Cloud keys (optional; UI-saved keys take precedence)
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    deepseek_api_key: str = ""
    monthly_budget_usd: float | None = None

    # Papers and parsing
    grobid_url: str = "http://grobid:8070"
    grobid_enabled: bool = True
    max_upload_mb: int = 50
    max_pages: int = 200
    chunk_target_tokens: int = 350
    embed_batch_size: int = 32

    # Discover feed
    openalex_api_key: str = ""  # optional; free key from openalex.org gives a larger daily budget
    discover_enabled: bool = True

    # Timeouts in seconds per task
    timeout_popover: float = 20
    timeout_explain: float = 60
    timeout_chat: float = 60
    timeout_paper_card: float = 300
    timeout_vision: float = 90

    @property
    def pdf_dir(self) -> Path:
        return self.data_dir / "pdfs"

    def env_api_key(self, provider: str) -> str:
        return {
            "openai": self.openai_api_key,
            "anthropic": self.anthropic_api_key,
            "deepseek": self.deepseek_api_key,
        }.get(provider, "")


@lru_cache
def get_settings() -> Settings:
    return Settings()
