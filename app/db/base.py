"""SQLAlchemy 2.x declarative base for platform database models."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Shared declarative base for all platform persistence models."""
