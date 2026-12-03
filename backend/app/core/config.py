from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "media-to-action"
    environment: str = "development"
    database_url: str = "sqlite:///./media_to_action.db"
    celery_broker_url: str = "redis://localhost:6379/0"
    celery_result_backend: str = "redis://localhost:6379/1"
    media_storage_dir: Path = Path("./data/uploads")
    media_temp_dir: Path = Path("./data/tmp")
    max_upload_bytes: int = 500 * 1024 * 1024
    ffmpeg_bin: str = "ffmpeg"
    ffprobe_bin: str = "ffprobe"
    transcriber_backend: str = "groq"
    groq_api_key: SecretStr | None = None
    groq_whisper_model: str = "whisper-large-v3-turbo"
    groq_llm_model: str = "openai/gpt-oss-120b"
    faster_whisper_model: str = "small"
    faster_whisper_device: str = "cpu"
    github_token: SecretStr | None = None
    github_api_url: str = "https://api.github.com"
    github_repository: str = ""
    github_default_labels: str = "media-to-action"
    destination_provider_class: str = "backend.app.services.providers.github.GitHubIssueProvider"
    analysis_validator_class: str = "backend.app.services.validation.identity.IdentityAnalysisValidator"
    api_base_url: str = "http://localhost:8000"
    worker_retry_limit: int = 5

    @property
    def github_labels(self) -> list[str]:
        return [label.strip() for label in self.github_default_labels.split(",") if label.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
