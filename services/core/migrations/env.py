from pathlib import Path
from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.engine import URL

config = context.config


def run_migrations_offline():
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    password = Path("/run/axis/postgres.password").read_text().rstrip("\n")
    url = URL.create(
        "postgresql+psycopg",
        username="axis_core",
        password=password,
        host="postgres",
        database="axis",
        query={"sslmode": "verify-full", "sslrootcert": "/run/axis/ca.crt", "connect_timeout": "3"},
    )
    engine = create_engine(url)
    with engine.connect() as connection:
        context.configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
