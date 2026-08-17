from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from stoa.config import Settings
from stoa.models import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# Resolve the DB URL OUTSIDE alembic's configparser, then hand it straight to create_engine.
# Precedence: a caller (e.g. a test) that sets a non-default sqlalchemy.url on the config wins;
# otherwise use the app's configured database_url (honors STOA_DATABASE_URL).
# Why bypass configparser for the URL: configparser treats `%` as interpolation syntax, and an
# RDS-generated password can contain a percent-encoded char (e.g. `%2C`). Routing such a URL
# through set_main_option / get_section raises "invalid interpolation syntax". So the resolved
# URL never goes back into configparser — create_engine parses it directly.
_explicit_url = config.get_main_option("sqlalchemy.url")
_default_url = "postgresql+psycopg://stoa:stoa@localhost:5432/stoa"
resolved_url = (
    _explicit_url if (_explicit_url and _explicit_url != _default_url)
    else Settings().database_url
)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(url=resolved_url, target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = create_engine(resolved_url, poolclass=pool.NullPool, future=True)
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
