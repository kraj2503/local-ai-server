from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):

    app_name: str = "Local AI Server"
    app_version: str = "0.1.0"

    api_v1_prefix: str = "/api/v1"

    default_model: str = "qwen2.5:3b"
    ollama_base_url: str = "http://localhost:11434"

    default_temperature: float = Field(default=0.7, ge=0, le=2)

    database_url: SecretStr | None =None

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )
    model_reasoning: dict[str, bool] = {
        "qwen3.5:4b": True,
        "qwen2.5:3b": False,
        "llama3:8b": False,
    }
    embedding_model: str = "nomic-embed-text"
    embedding_dimensions: int = 768
    memory_top_k: int = 5
    memory_min_similarity: float = 0.40
    # Automatic memory extraction
    memory_extraction_enabled: bool = True
    memory_extraction_model: str = "qwen2.5:3b"
    memory_extraction_temperature: float = 0.0

@lru_cache
def get_settings() -> Settings:
    return Settings()
