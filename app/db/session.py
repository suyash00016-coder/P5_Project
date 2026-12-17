"""PostgreSQL connection, SQLAlchemy session lifecycle, and safe error handling."""

import logging
from collections.abc import Generator
from contextlib import contextmanager

from fastapi import Request
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.observability.logging import log_event


class DatabaseOperationError(Exception):
    """Safe database failure raised without leaking connection strings or credentials."""

    def __init__(
        self,
        *,
        code: str = "DATABASE_ERROR",
        message: str = "Platform persistence service is temporarily unavailable.",
        http_status: int = 503,
        retryable: bool = True,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.retryable = retryable


class DatabaseManager:
    """Manages SQLAlchemy engine and session factory for a specific database URL."""

    def __init__(self, settings: Settings) -> None:
        database_url = settings.get_effective_database_url()
        self.engine: Engine = create_engine(
            database_url,
            echo=settings.db_echo,
            pool_pre_ping=settings.db_pool_pre_ping,
            future=True,
        )
        self.session_factory = sessionmaker(
            bind=self.engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
            class_=Session,
        )

    @contextmanager
    def session_scope(self) -> Generator[Session, None, None]:
        """Provide a transactional SQLAlchemy session with safe rollback and close."""
        session = self.session_factory()
        try:
            yield session
            session.commit()
        except DatabaseOperationError:
            session.rollback()
            raise
        except SQLAlchemyError as exc:
            session.rollback()
            log_event(
                logging.ERROR,
                "Database transaction failed",
                service="platform-db",
                operation="session_scope",
                status="error",
                error_code="DATABASE_ERROR",
            )
            raise DatabaseOperationError() from exc
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def check_connectivity(self) -> bool:
        """Execute a lightweight SELECT 1 health probe."""
        try:
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True
        except SQLAlchemyError:
            log_event(
                logging.ERROR,
                "Database connectivity check failed",
                service="platform-db",
                operation="health_check",
                status="error",
                error_code="DATABASE_ERROR",
            )
            return False

    def dispose(self) -> None:
        """Dispose pooled connections cleanly on application shutdown."""
        self.engine.dispose()


def get_db(request: Request) -> Generator[Session, None, None]:
    """FastAPI dependency yielding a request-scoped SQLAlchemy session."""
    db_manager: DatabaseManager | None = getattr(request.app.state, "db_manager", None)
    if db_manager is None:
        raise DatabaseOperationError(
            code="DATABASE_NOT_INITIALIZED",
            message="Platform persistence manager is not initialized.",
            http_status=503,
            retryable=True,
        )

    session = db_manager.session_factory()
    try:
        yield session
    except DatabaseOperationError:
        session.rollback()
        raise
    except SQLAlchemyError as exc:
        session.rollback()
        log_event(
            logging.ERROR,
            "Database session error during API request",
            service="platform-db",
            operation="get_db",
            status="error",
            error_code="DATABASE_ERROR",
        )
        raise DatabaseOperationError() from exc
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
