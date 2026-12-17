"""Application configuration loaded from environment variables."""

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Central configuration for the Enterprise FinAI Integration Platform."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = Field(default="Enterprise FinAI Integration Platform")
    app_env: str = Field(default="development")
    api_version: str = Field(default="v1")
    log_level: str = Field(default="INFO")

    # PostgreSQL database configuration (loaded from environment / .env)
    database_url: str | None = Field(default=None)
    test_database_url: str | None = Field(default=None)
    db_echo: bool = Field(default=False)
    db_pool_pre_ping: bool = Field(default=True)
    auto_init_db: bool = Field(default=True)

    # JWT & Initial Admin Bootstrap configuration (loaded from environment / .env)
    jwt_secret_key: str | None = Field(default=None)
    jwt_algorithm: str = Field(default="HS256")
    jwt_access_token_expire_minutes: int = Field(default=30, ge=1, le=1440)
    initial_admin_username: str | None = Field(default=None)
    initial_admin_email: str | None = Field(default=None)
    initial_admin_password: str | None = Field(default=None)

    # Phase 5 bounded workflow orchestration settings
    workflow_max_step_retries: int = Field(default=1, ge=0, le=2)

    # Phase 6B real service lifecycle management settings
    lifecycle_config_path: str = Field(default="config/services_lifecycle.json")
    lifecycle_auto_start: bool = Field(default=True)
    lifecycle_workers: int = Field(default=1, ge=1)

    # Phase 8 document upload limit (bytes; default 5 MiB)
    document_upload_max_bytes: int = Field(default=5 * 1024 * 1024, ge=1024, le=20 * 1024 * 1024)

    # Project 1: Document Intelligence service settings
    document_ai_base_url: str = Field(default="http://127.0.0.1:8001")
    document_ai_mode: Literal["mock", "real"] = Field(default="mock")
    document_ai_connect_timeout_seconds: float = Field(default=2.0, gt=0.0)
    document_ai_read_timeout_seconds: float = Field(default=5.0, gt=0.0)
    document_ai_health_path: str = Field(default="/health")
    document_ai_extract_path: str = Field(default="/api/v1/extract")

    # Project 2: Explainable Credit Risk service settings
    risk_ai_base_url: str = Field(default="http://127.0.0.1:8002")
    risk_ai_mode: Literal["mock", "real"] = Field(default="mock")
    risk_ai_connect_timeout_seconds: float = Field(default=2.0, gt=0.0)
    risk_ai_read_timeout_seconds: float = Field(default=5.0, gt=0.0)
    risk_ai_health_path: str = Field(default="/health")
    risk_ai_evaluate_path: str = Field(default="/api/v1/evaluate")

    # Project 3: Multilingual Voice AI service settings
    voice_ai_base_url: str = Field(default="http://127.0.0.1:8003")
    voice_ai_mode: Literal["mock", "real"] = Field(default="mock")
    voice_ai_connect_timeout_seconds: float = Field(default=2.0, gt=0.0)
    voice_ai_read_timeout_seconds: float = Field(default=5.0, gt=0.0)
    voice_ai_health_path: str = Field(default="/health")
    voice_ai_assist_path: str = Field(default="/api/v1/assist")

    # Project 4: Agentic Workflow service settings
    agentic_workflow_base_url: str = Field(default="http://127.0.0.1:8004")
    agentic_workflow_mode: Literal["mock", "real"] = Field(default="mock")
    agentic_workflow_connect_timeout_seconds: float = Field(default=2.0, gt=0.0)
    agentic_workflow_read_timeout_seconds: float = Field(default=5.0, gt=0.0)
    agentic_workflow_health_path: str = Field(default="/health")
    agentic_workflow_cases_path: str = Field(default="/api/v1/cases")

    def get_effective_database_url(self) -> str:
        """Return the active PostgreSQL URL for development or test without exposing secrets."""
        selected = self.test_database_url if self.app_env == "test" else self.database_url
        if not selected:
            var_name = "TEST_DATABASE_URL" if self.app_env == "test" else "DATABASE_URL"
            raise RuntimeError(f"Missing required database environment variable: {var_name}")
        if not selected.startswith("postgresql"):
            raise RuntimeError("Configured database URL must target PostgreSQL.")
        return selected

    def get_jwt_secret_key(self) -> str:
        """Return the configured JWT signing key without using hardcoded defaults."""
        if not self.jwt_secret_key or self.jwt_secret_key.startswith("CHANGE_ME"):
            raise RuntimeError("JWT_SECRET_KEY is not configured.")
        if len(self.jwt_secret_key) < 16:
            raise RuntimeError("JWT_SECRET_KEY must be at least 16 characters.")
        return self.jwt_secret_key


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()
