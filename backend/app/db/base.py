"""Base class for all database tables (SQLAlchemy models).

Every table class will inherit from `Base`, e.g. `class Incident(Base): ...`
(from P1). Alembic reads `Base.metadata` to see which tables should exist.
"""

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

# Predictable names for indexes and constraints. Without this, Postgres
# invents names, and later migrations that drop or rename them get fragile.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
