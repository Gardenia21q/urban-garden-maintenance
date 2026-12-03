"""Alembic entry point for the MySQL database."""

from alembic import context

from garden_app.database import create_database_engine


def run_migrations() -> None:
    if context.is_offline_mode():
        raise RuntimeError("Run migrations against a validated MySQL database.")

    engine = create_database_engine()
    try:
        with engine.connect() as connection:
            context.configure(connection=connection)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


run_migrations()
