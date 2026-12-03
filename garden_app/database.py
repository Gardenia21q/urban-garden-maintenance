"""Database connection settings shared by scripts and migrations."""

import os
from threading import Lock

from flask import current_app

from sqlalchemy import URL, create_engine
from sqlalchemy.engine import Engine

SCHEMA_NAME = "garden_maintenance"
_engine_lock = Lock()


def connection_url(*, database: str | None = SCHEMA_NAME) -> URL:
    user = os.environ.get("GARDEN_DB_USER", "").strip()
    password = os.environ.get("GARDEN_DB_PASSWORD", "")
    if not user or not password.strip():
        raise ValueError("Set GARDEN_DB_USER and GARDEN_DB_PASSWORD.")
    try:
        port = int(os.environ.get("GARDEN_DB_PORT", "3306"))
    except ValueError:
        raise ValueError("GARDEN_DB_PORT must be an integer between 1 and 65535.") from None
    if not 1 <= port <= 65535:
        raise ValueError("GARDEN_DB_PORT must be an integer between 1 and 65535.")
    return URL.create(
        "mysql+pymysql",
        username=user,
        password=password,
        host=os.environ.get("GARDEN_DB_HOST", "127.0.0.1"),
        port=port,
        database=database,
        query={"charset": "utf8mb4"},
    )


def create_database_engine(*, database: str | None = SCHEMA_NAME) -> Engine:
    return create_engine(
        connection_url(database=database),
        isolation_level="REPEATABLE READ",
        connect_args={"connect_timeout": 5, "init_command": "SET SESSION time_zone = '+00:00'"},
        pool_pre_ping=True,
    )


def app_database_engine() -> Engine:
    engine = current_app.extensions.get("database_engine")
    if engine is not None:
        return engine
    with _engine_lock:
        engine = current_app.extensions.get("database_engine")
        if engine is None:
            engine = create_database_engine()
            current_app.extensions["database_engine"] = engine
    return engine
