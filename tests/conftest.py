"""Shared pytest fixtures for unit, contract, and PostgreSQL integration tests."""

import secrets

import httpx
import pytest

from app.adapters.agentic_workflow import AgenticWorkflowAdapter
from app.adapters.document_ai import DocumentAIAdapter
from app.adapters.risk_ai import RiskAIAdapter
from app.adapters.voice_ai import VoiceAIAdapter
from app.api.v1.deps import (
    get_agentic_workflow_adapter,
    get_document_ai_adapter,
    get_risk_ai_adapter,
    get_voice_ai_adapter,
)
from app.core.config import Settings
from app.core.security import UserRole, create_access_token
from app.db.base import Base
from app.db.init_db import init_database
from app.db.session import DatabaseManager
from app.main import create_app
from app.services.user_service import create_user
from mock_services.agentic_workflow_mock import app as mock_agentic_workflow_app
from mock_services.document_ai_mock import app as mock_document_ai_app
from mock_services.risk_ai_mock import app as mock_risk_ai_app
from mock_services.voice_ai_mock import app as mock_voice_ai_app


@pytest.fixture
def anyio_backend() -> str:
    """Force anyio tests to run on asyncio."""
    return "asyncio"


@pytest.fixture(scope="session")
def test_settings() -> Settings:
    """Return isolated platform settings targeting finai_platform_test."""
    settings = Settings(
        app_name="Enterprise FinAI Integration Platform",
        app_env="test",
        api_version="v1",
        log_level="INFO",
        jwt_secret_key=secrets.token_urlsafe(32),
        jwt_algorithm="HS256",
        jwt_access_token_expire_minutes=30,
        initial_admin_username=None,
        initial_admin_email=None,
        initial_admin_password=None,
        document_ai_base_url="http://mock-document-ai.local",
        document_ai_mode="mock",
        document_ai_connect_timeout_seconds=1.0,
        document_ai_read_timeout_seconds=2.0,
        risk_ai_base_url="http://mock-risk-ai.local",
        risk_ai_mode="mock",
        risk_ai_connect_timeout_seconds=1.0,
        risk_ai_read_timeout_seconds=2.0,
        voice_ai_base_url="http://mock-voice-ai.local",
        voice_ai_mode="mock",
        voice_ai_connect_timeout_seconds=1.0,
        voice_ai_read_timeout_seconds=2.0,
        agentic_workflow_base_url="http://mock-agentic-workflow.local",
        agentic_workflow_mode="mock",
        agentic_workflow_connect_timeout_seconds=1.0,
        agentic_workflow_read_timeout_seconds=2.0,
    )
    db_url = settings.get_effective_database_url()
    assert db_url.endswith("/finai_platform_test"), (
        "Automated tests must run strictly against the isolated finai_platform_test database."
    )
    return settings


@pytest.fixture(scope="session", autouse=True)
def prepare_test_database(test_settings: Settings) -> dict[str, dict[str, object]]:
    """Reset finai_platform_test schema once per session and seed ephemeral test users."""
    manager = DatabaseManager(test_settings)
    seeded_users: dict[str, dict[str, object]] = {}
    try:
        Base.metadata.drop_all(bind=manager.engine)
        init_database(manager, test_settings)
        with manager.session_scope() as session:
            specs: list[tuple[str, UserRole]] = [
                ("test_admin", "admin"),
                ("test_operator", "operator"),
                ("test_viewer", "viewer"),
            ]
            for username, role in specs:
                password = secrets.token_urlsafe(16)
                user = create_user(
                    session,
                    username=username,
                    email=f"{username}@finai.test",
                    password=password,
                    role=role,
                    is_active=True,
                    request_id="pytest_seed",
                )
                seeded_users[role] = {
                    "id": user.id,
                    "username": user.username,
                    "password": password,
                    "role": role,
                }
        return seeded_users
    finally:
        manager.dispose()


def _make_auth_header(
    prepare_test_database: dict[str, dict[str, object]],
    test_settings: Settings,
    role: UserRole,
) -> dict[str, str]:
    info = prepare_test_database[role]
    token, _ = create_access_token(
        user_id=int(info["id"]),
        username=str(info["username"]),
        role=role,
        settings=test_settings,
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def admin_headers(prepare_test_database, test_settings: Settings) -> dict[str, str]:
    """Authorization header for the seeded admin test user."""
    return _make_auth_header(prepare_test_database, test_settings, "admin")


@pytest.fixture
def operator_headers(prepare_test_database, test_settings: Settings) -> dict[str, str]:
    """Authorization header for the seeded operator test user."""
    return _make_auth_header(prepare_test_database, test_settings, "operator")


@pytest.fixture
def viewer_headers(prepare_test_database, test_settings: Settings) -> dict[str, str]:
    """Authorization header for the seeded viewer test user."""
    return _make_auth_header(prepare_test_database, test_settings, "viewer")


@pytest.fixture
def synthetic_extract_payload() -> dict[str, object]:
    """Return a strictly synthetic Document Intelligence request payload."""
    return {
        "document_id": "syn_doc_001",
        "document_type": "synthetic_statement",
        "filename": "synthetic_statement_001.txt",
        "content_type": "text/plain",
        "content": "applicant: Synthetic Applicant Alpha\nperiod: 2026-03\nnote: synthetic test input",
        "metadata": {"source": "pytest"},
    }


@pytest.fixture
def synthetic_risk_payload() -> dict[str, object]:
    """Return a strictly synthetic Explainable Credit Risk request payload."""
    return {
        "case_id": "syn_case_001",
        "applicant_alias": "Synthetic Applicant Alpha",
        "monthly_synthetic_income": 5000.0,
        "monthly_synthetic_obligations": 1200.0,
        "synthetic_credit_utilization": 0.25,
        "synthetic_history_months": 36,
        "requested_synthetic_amount": 15000.0,
        "currency": "SYN",
        "metadata": {"source": "pytest"},
    }


@pytest.fixture
def synthetic_voice_payload() -> dict[str, object]:
    """Return a strictly synthetic Multilingual Voice AI request payload."""
    return {
        "session_id": "syn_sess_001",
        "query_text": "What is the status of my synthetic case?",
        "language": "hi",
        "channel": "text",
        "case_id": "syn_case_001",
        "metadata": {"source": "pytest"},
    }


@pytest.fixture
def synthetic_workflow_payload() -> dict[str, object]:
    """Return a strictly synthetic Agentic Workflow request payload."""
    return {
        "case_reference": "syn_case_001",
        "applicant_alias": "Synthetic Applicant Alpha",
        "document_id": "syn_doc_001",
        "educational_risk_score": 29.35,
        "risk_category": "low",
        "summary_notes": "Synthetic onboarding case ready for bounded checkpoint.",
        "require_human_review": True,
        "metadata": {"source": "pytest"},
    }


@pytest.fixture
def make_gateway_app(request: pytest.FixtureRequest, test_settings: Settings):
    """Factory creating a FastAPI gateway app wired to PostgreSQL test DB and mock transports."""

    def _factory(
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        risk_transport: httpx.AsyncBaseTransport | None = None,
        voice_transport: httpx.AsyncBaseTransport | None = None,
        workflow_transport: httpx.AsyncBaseTransport | None = None,
        override_adapters: bool = True,
    ):
        app = create_app(custom_settings=test_settings)
        init_database(app.state.db_manager, test_settings)
        request.addfinalizer(app.state.db_manager.dispose)

        doc_client = httpx.AsyncClient(
            transport=transport or httpx.ASGITransport(app=mock_document_ai_app),
            base_url=test_settings.document_ai_base_url,
        )
        if override_adapters:
            risk_client = httpx.AsyncClient(
                transport=risk_transport or httpx.ASGITransport(app=mock_risk_ai_app),
                base_url=test_settings.risk_ai_base_url,
            )
            voice_client = httpx.AsyncClient(
                transport=voice_transport or httpx.ASGITransport(app=mock_voice_ai_app),
                base_url=test_settings.voice_ai_base_url,
            )
            workflow_client = httpx.AsyncClient(
                transport=workflow_transport or httpx.ASGITransport(app=mock_agentic_workflow_app),
                base_url=test_settings.agentic_workflow_base_url,
            )

            doc_adapter = DocumentAIAdapter(settings=test_settings, http_client=doc_client)
            risk_adapter = RiskAIAdapter(settings=test_settings, http_client=risk_client)
            voice_adapter = VoiceAIAdapter(settings=test_settings, http_client=voice_client)
            workflow_adapter = AgenticWorkflowAdapter(
                settings=test_settings, http_client=workflow_client
            )

            app.dependency_overrides[get_document_ai_adapter] = lambda: doc_adapter
            app.dependency_overrides[get_risk_ai_adapter] = lambda: risk_adapter
            app.dependency_overrides[get_voice_ai_adapter] = lambda: voice_adapter
            app.dependency_overrides[get_agentic_workflow_adapter] = lambda: workflow_adapter

        return app, doc_client

    return _factory
