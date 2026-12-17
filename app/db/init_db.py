"""Database schema initialization, lightweight column checks, and seeding."""

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.base import Base
from app.db.bootstrap_admin import bootstrap_initial_admin
from app.db.models import ServiceRegistry
from app.db.session import DatabaseManager


def default_service_definitions(settings: Settings) -> list[dict[str, object]]:
    """Return the four baseline AI services configured from environment settings."""
    return [
        {
            "service_name": "document-intelligence",
            "base_url": settings.document_ai_base_url,
            "api_version": settings.api_version,
            "enabled": True,
            "mode": settings.document_ai_mode,
            "health_endpoint": settings.document_ai_health_path,
        },
        {
            "service_name": "risk-ai",
            "base_url": settings.risk_ai_base_url,
            "api_version": settings.api_version,
            "enabled": True,
            "mode": settings.risk_ai_mode,
            "health_endpoint": settings.risk_ai_health_path,
        },
        {
            "service_name": "voice-ai",
            "base_url": settings.voice_ai_base_url,
            "api_version": settings.api_version,
            "enabled": True,
            "mode": settings.voice_ai_mode,
            "health_endpoint": settings.voice_ai_health_path,
        },
        {
            "service_name": "agentic-workflow",
            "base_url": settings.agentic_workflow_base_url,
            "api_version": settings.api_version,
            "enabled": True,
            "mode": settings.agentic_workflow_mode,
            "health_endpoint": settings.agentic_workflow_health_path,
        },
    ]


def seed_default_services(session: Session, settings: Settings) -> int:
    """Insert missing default AI services without overwriting existing entries."""
    inserted = 0
    for item in default_service_definitions(settings):
        exists = (
            session.query(ServiceRegistry)
            .filter(ServiceRegistry.service_name == item["service_name"])
            .first()
        )
        if exists is None:
            session.add(ServiceRegistry(**item))
            inserted += 1
    session.commit()
    return inserted


def _ensure_phase_schema_columns(db_manager: DatabaseManager) -> None:
    """Apply idempotent Phase 4-5 additive columns on existing PostgreSQL databases."""
    if db_manager.engine.dialect.name != "postgresql":
        return
    statements = [
        "ALTER TABLE audit_events ADD COLUMN IF NOT EXISTS actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL",
        "ALTER TABLE workflow_runs ADD COLUMN IF NOT EXISTS workflow_type VARCHAR(64) NOT NULL DEFAULT 'single_service'",
        "ALTER TABLE workflow_runs ADD COLUMN IF NOT EXISTS current_step VARCHAR(64)",
        "ALTER TABLE workflow_runs ADD COLUMN IF NOT EXISTS idempotency_key VARCHAR(128)",
        "ALTER TABLE workflow_runs ADD COLUMN IF NOT EXISTS actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL",
        "ALTER TABLE workflow_runs ADD COLUMN IF NOT EXISTS error_code VARCHAR(64)",
        "ALTER TABLE workflow_runs ADD COLUMN IF NOT EXISTS error_message VARCHAR(255)",
        "ALTER TABLE workflow_runs ADD COLUMN IF NOT EXISTS result_summary TEXT",
        "ALTER TABLE workflow_runs ADD COLUMN IF NOT EXISTS reviewed_by INTEGER REFERENCES users(id) ON DELETE SET NULL",
        "ALTER TABLE workflow_runs ADD COLUMN IF NOT EXISTS reviewer_username VARCHAR(64)",
        "ALTER TABLE workflow_runs ADD COLUMN IF NOT EXISTS review_decision VARCHAR(16)",
        "ALTER TABLE workflow_runs ADD COLUMN IF NOT EXISTS review_notes VARCHAR(500)",
        "ALTER TABLE workflow_runs ADD COLUMN IF NOT EXISTS reviewed_at TIMESTAMPTZ",
        "ALTER TABLE workflow_steps ADD COLUMN IF NOT EXISTS retry_count INTEGER NOT NULL DEFAULT 0",
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_workflow_runs_idempotency_key ON workflow_runs (idempotency_key)",
        "CREATE INDEX IF NOT EXISTS ix_workflow_runs_workflow_type ON workflow_runs (workflow_type)",
    ]
    with db_manager.engine.begin() as conn:
        for stmt in statements:
            conn.execute(text(stmt))


def init_database(db_manager: DatabaseManager, settings: Settings) -> None:
    """Create tables if missing, seed services, and run safe admin bootstrap."""
    Base.metadata.create_all(bind=db_manager.engine)
    _ensure_phase_schema_columns(db_manager)
    with db_manager.session_scope() as session:
        seed_default_services(session, settings)
        bootstrap_initial_admin(session, settings)


if __name__ == "__main__":
    current_settings = get_settings()
    manager = DatabaseManager(current_settings)
    try:
        init_database(manager, current_settings)
        print("Database schema initialized, services verified, and admin bootstrap checked.")
    finally:
        manager.dispose()
