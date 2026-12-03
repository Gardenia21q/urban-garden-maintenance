"""Check the development dependencies and optionally connect to MySQL."""

import argparse
import os
import sys
from importlib.metadata import version

from flask import Flask, render_template_string
from sqlalchemy import URL, create_engine, text
from sqlalchemy.exc import SQLAlchemyError


def check_packages() -> None:
    print(f"Python {sys.version.split()[0]}")
    for package in ("Flask", "SQLAlchemy", "PyMySQL", "alembic"):
        print(f"{package} {version(package)}")

    app = Flask(__name__)
    with app.app_context():
        rendered = render_template_string("<p>{{ name }}</p>", name="<园林>")
    if rendered != "<p>&lt;园林&gt;</p>":
        raise RuntimeError("HTML template rendering and escaping check failed.")
    print("HTML template rendering and escaping: OK")


def check_mysql() -> None:
    username = os.getenv("GARDEN_DB_USER", "").strip()
    password = os.getenv("GARDEN_DB_PASSWORD", "")
    if not username or not password.strip():
        raise ValueError("Set GARDEN_DB_USER and GARDEN_DB_PASSWORD before checking MySQL.")

    try:
        port = int(os.getenv("GARDEN_DB_PORT", "3306"))
    except ValueError:
        raise ValueError("GARDEN_DB_PORT must be an integer between 1 and 65535.") from None
    if not 1 <= port <= 65535:
        raise ValueError("GARDEN_DB_PORT must be an integer between 1 and 65535.")

    url = URL.create(
        drivername="mysql+pymysql",
        username=username,
        password=password,
        host=os.getenv("GARDEN_DB_HOST", "127.0.0.1"),
        port=port,
        query={"charset": "utf8mb4"},
    )
    engine = create_engine(
        url,
        isolation_level="REPEATABLE READ",
        connect_args={"connect_timeout": 5},
    )
    try:
        with engine.connect() as connection:
            result = connection.execute(
                text("SELECT 1, VERSION(), @@transaction_isolation, @@character_set_connection")
            ).one()
    except SQLAlchemyError:
        raise RuntimeError(
            "MySQL connection or read-only check failed. Verify host, port and credentials."
        ) from None
    finally:
        engine.dispose()

    value, server_version, isolation, charset = result
    if value != 1 or isolation != "REPEATABLE-READ" or charset != "utf8mb4":
        raise RuntimeError("MySQL session does not match the expected connection settings.")
    if server_version.split("-", 1)[0] != "8.0.44":
        raise RuntimeError("The connected server is not the project baseline MySQL 8.0.44.")
    print(f"MySQL {server_version}: SELECT 1 OK ({isolation}, {charset})")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-mysql", action="store_true", help="run a read-only MySQL check")
    args = parser.parse_args()
    try:
        check_packages()
        if args.check_mysql:
            check_mysql()
    except (RuntimeError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
