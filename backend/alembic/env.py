from logging.config import fileConfig
import sys
from pathlib import Path

from sqlalchemy import pool, create_engine
from sqlalchemy.engine import Connection, make_url

from alembic import context

# Add the app directory to the path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db.base import Base
from app.core.config import get_settings

# Import all models here for autogenerate support
from app.models import User, Department, Role, Permission, RolePermission

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# The database URL comes from settings (with the sync driver for migrations) and is
# passed to SQLAlchemy as a URL object. It deliberately never goes through
# config.set_main_option(): Alembic stores main options via ConfigParser, which
# rejects the "%" of a percent-encoded password (e.g. "p%40ss") as interpolation.
settings = get_settings()
database_url = make_url(settings.database_url)
if database_url.get_driver_name() == "asyncpg":
    database_url = database_url.set(drivername=f"{database_url.get_backend_name()}+psycopg2")

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# add your model's MetaData object here
# for 'autogenerate' support
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    context.configure(
        url=database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        transaction_per_migration=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    connectable = create_engine(
        database_url,
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            transaction_per_migration=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
