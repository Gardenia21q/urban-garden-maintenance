"""Synthetic identities and a controllable UTC clock for tests."""

from dataclasses import dataclass
from datetime import datetime, timedelta
import os
from pathlib import Path
import secrets
import tempfile

from sqlalchemy import text
from sqlalchemy.engine import Connection
from garden_app.auth import password_hash
from garden_app.database import create_database_engine

FIXTURE_ACCOUNTS = {
    "test_admin": "系统管理员",
    "test_resource": "绿地资源管理员",
    "test_team_a": "养护班组长",
    "test_team_b": "养护班组长",
    "test_pest_a": "植保技术员",
    "test_pest_b": "植保技术员",
    "test_facility": "设施运维人员",
    "test_institution": "园林管理机构人员",
    "test_public_a": "公众用户",
    "test_public_b": "公众用户",
}


@dataclass
class FixtureClock:
    current: datetime

    def __call__(self) -> datetime:
        return self.current

    def advance(self, delta: timedelta) -> None:
        self.current += delta


def fixture_engine():
    expected = Path(os.getenv("GARDEN_TEST_DATADIR", "")).resolve()
    if expected.parent.parent != Path(tempfile.gettempdir()).resolve() or not expected.parent.name.startswith("garden_test_"):
        raise RuntimeError("Use the disposable MySQL test runner.")
    engine = create_database_engine()
    try:
        with engine.connect() as connection:
            datadir = connection.execute(text("SELECT @@datadir")).scalar_one()
            if Path(datadir).resolve() != expected:
                raise RuntimeError("The connected MySQL instance is not the disposable test server.")
    except Exception:
        engine.dispose()
        raise
    return engine


def seed_accounts(connection: Connection) -> str:
    password = secrets.token_urlsafe(24)
    for username, role in FIXTURE_ACCOUNTS.items():
        account = connection.execute(
            text("INSERT INTO user_account(username,password_hash) VALUES (:username,:hash)"),
            {"username": username, "hash": password_hash(password)},
        ).lastrowid
        role_id = connection.execute(
            text("SELECT role_id FROM role WHERE role_name=:role"), {"role": role}
        ).scalar_one()
        connection.execute(
            text("INSERT INTO user_role(user_account_id,role_id) VALUES (:account,:role)"),
            {"account": account, "role": role_id},
        )
    return password
