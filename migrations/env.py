"""Alembic environment.

The database URL comes from the environment, never from alembic.ini — the same
12-factor rule the services follow, and the reason no DSN is committed.

Migrations run as a separate step in the deploy pipeline, not from application
startup. Startup migrations race when several replicas boot at once, and they
make a rollback impossible: the new schema is already live before the new code is
known to be healthy.
"""

from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from coach_platform.models import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

database_url = os.environ.get("DATABASE_URL")
if not database_url:
    raise RuntimeError("DATABASE_URL is not set")

# Alembic runs synchronously; strip the async driver if one was supplied.
config.set_main_option(
    "sqlalchemy.url",
    database_url.replace("+asyncpg", "").replace("postgresql://", "postgresql+psycopg://"),
)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
