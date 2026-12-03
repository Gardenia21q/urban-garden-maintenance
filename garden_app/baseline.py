"""Initialize the original SQL baseline or adopt an exact existing schema."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

from .database import SCHEMA_NAME, connection_url, create_database_engine

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "sql" / "01_schema.sql"
MANIFEST_PATH = ROOT / "migrations" / "baseline.json"
REVISION = "0001_baseline"
VERSION_TABLE = "alembic_version"


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def schema_objects(connection: Connection) -> dict[str, str]:
    rows = connection.execute(
        text("SELECT TABLE_NAME, TABLE_TYPE FROM information_schema.TABLES "
             "WHERE TABLE_SCHEMA = :schema"),
        {"schema": SCHEMA_NAME},
    )
    return dict(rows.all())


def schema_signature(connection: Connection) -> dict[str, str]:
    prepare = connection.dialect.identifier_preparer.quote_identifier
    objects = schema_objects(connection)
    if any(kind != "BASE TABLE" for kind in objects.values()):
        raise RuntimeError("Baseline has unexpected views or non-table objects.")
    signature = {}
    for table in sorted(set(objects) - {VERSION_TABLE}):
        ddl = connection.exec_driver_sql(
            f"SHOW CREATE TABLE {prepare(SCHEMA_NAME)}.{prepare(table)}"
        ).one()[1]
        # AUTO_INCREMENT values are row-data state, not part of the schema.
        ddl = re.sub(r"\bAUTO_INCREMENT=\d+\s*", "", ddl.replace("\r\n", "\n"))
        signature[table] = digest(ddl.encode("utf-8"))
    triggers = connection.execute(
        text("SELECT TRIGGER_NAME, EVENT_OBJECT_TABLE, ACTION_TIMING, EVENT_MANIPULATION, "
             "ACTION_STATEMENT, SQL_MODE, ACTION_ORDER FROM information_schema.TRIGGERS "
             "WHERE TRIGGER_SCHEMA = :schema ORDER BY TRIGGER_NAME"),
        {"schema": SCHEMA_NAME},
    )
    for row in triggers:
        name, *definition = row
        material = json.dumps(definition, ensure_ascii=False).replace("\\r\\n", "\\n")
        signature[f"trigger:{name}"] = digest(material.encode("utf-8"))
    return signature


def verify_baseline(connection: Connection, manifest: dict) -> None:
    actual = schema_signature(connection)
    expected = manifest["objects"]
    changed = sorted(key for key in actual.keys() | expected.keys()
                     if actual.get(key) != expected.get(key))
    if changed:
        raise RuntimeError("Baseline structure differs: " + ", ".join(changed))
    roles = set(connection.execute(text("SELECT role_name FROM role")).scalars())
    if roles != set(manifest["roles"]):
        raise RuntimeError("Baseline role dictionary differs.")


def import_source(sql: bytes) -> None:
    executable = shutil.which("mysql")
    if executable is None:
        raise RuntimeError("MySQL client mysql was not found on PATH.")
    url = connection_url(database=None)
    process = subprocess.run(
        [executable, "--no-defaults", "--protocol=TCP", "--host", url.host,
         "--port", str(url.port), "--user", url.username, "--default-character-set=utf8mb4"],
        input=sql,
        capture_output=True,
        env=dict(os.environ, MYSQL_PWD=url.password),
        timeout=90,
    )
    if process.returncode:
        detail = re.search(rb"ERROR (\d+).*?at line (\d+)", process.stderr)
        location = f" (error {detail[1].decode()}, line {detail[2].decode()})" if detail else ""
        if detail and detail[1] == b"1419":
            raise RuntimeError(
                "Baseline trigger import requires an authorized MySQL maintenance account"
                + location + "."
            )
        raise RuntimeError(f"Baseline SQL import failed{location}.")


def initialize() -> str:
    sql = SOURCE.read_bytes()
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    if digest(sql) != manifest["source_sha256"]:
        raise RuntimeError("The original baseline SQL checksum does not match the manifest.")

    admin_engine = create_database_engine(database=None)
    try:
        with admin_engine.connect() as admin:
            if admin.execute(text("SELECT VERSION()")).scalar_one().split("-", 1)[0] != "8.0.44":
                raise RuntimeError("This baseline was validated for MySQL 8.0.44.")
            acquired = admin.execute(text("SELECT GET_LOCK('garden_maintenance:baseline', 10)"))
            if acquired.scalar_one() != 1:
                raise RuntimeError("Another process is initializing the baseline.")
            try:
                if not schema_objects(admin):
                    import_source(sql)
                engine = create_database_engine()
                try:
                    with engine.connect() as connection:
                        verify_baseline(connection, manifest)
                        current = MigrationContext.configure(connection).get_current_heads()
                finally:
                    engine.dispose()
                if current == (REVISION,):
                    return f"Baseline already verified at {REVISION}."
                if current:
                    raise RuntimeError("Database already has another migration version.")
                command.stamp(Config(str(ROOT / "alembic.ini")), REVISION)
                return f"Baseline verified and recorded at {REVISION}."
            finally:
                admin.execute(text("SELECT RELEASE_LOCK('garden_maintenance:baseline')"))
    finally:
        admin_engine.dispose()


def main() -> int:
    try:
        print(initialize())
    except (SQLAlchemyError, subprocess.SubprocessError):
        print("Baseline initialization failed. Check MySQL connectivity and privileges.", file=sys.stderr)
        return 1
    except (OSError, RuntimeError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
