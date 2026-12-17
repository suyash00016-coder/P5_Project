"""Safe initial administrator bootstrap driven strictly by environment variables."""

import logging

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.models import User
from app.db.session import DatabaseManager
from app.observability.logging import log_event
from app.services.user_service import create_user


def bootstrap_initial_admin(session: Session, settings: Settings) -> User | None:
    """Create the initial admin user from env vars only if none exists yet."""
    username = (settings.initial_admin_username or "").strip()
    email = (settings.initial_admin_email or "").strip().lower()
    password = settings.initial_admin_password or ""

    if (
        not username
        or not email
        or not password
        or password.startswith("CHANGE_ME")
    ):
        log_event(
            logging.INFO,
            "Initial admin bootstrap skipped: environment credentials not configured",
            service="platform-auth",
            operation="bootstrap_initial_admin",
            status="skipped",
        )
        return None

    existing_admin = session.scalar(select(User).where(User.role == "admin"))
    if existing_admin is not None:
        return None

    existing_identity = session.scalar(
        select(User).where(or_(User.username == username, User.email == email))
    )
    if existing_identity is not None:
        return None

    created = create_user(
        session,
        username=username,
        email=email,
        password=password,
        role="admin",
        is_active=True,
        actor_id=None,
        request_id="bootstrap",
        audit_action="ADMIN_BOOTSTRAP",
    )
    log_event(
        logging.INFO,
        "Initial administrator account created",
        service="platform-auth",
        operation="bootstrap_initial_admin",
        status="success",
        extra_metadata={"username": created.username, "role": created.role},
    )
    return created


if __name__ == "__main__":
    current_settings = get_settings()
    manager = DatabaseManager(current_settings)
    try:
        with manager.session_scope() as db_session:
            admin = bootstrap_initial_admin(db_session, current_settings)
            if admin is not None:
                print(f"Initial administrator '{admin.username}' created.")
            else:
                print("Initial administrator bootstrap skipped or admin already exists.")
    finally:
        manager.dispose()
