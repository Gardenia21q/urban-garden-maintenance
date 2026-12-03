"""FND-04 fixture reproducibility and isolation tests."""

from datetime import UTC, datetime, timedelta
import os
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from sqlalchemy import text
from werkzeug.security import check_password_hash

from garden_app import create_app
from tests.fixtures import FIXTURE_ACCOUNTS, FixtureClock, fixture_engine, seed_accounts


class ClockTests(unittest.TestCase):
    def test_injected_clock_advances_without_changing_system_time(self):
        initial = datetime(2026, 12, 2, tzinfo=UTC)
        clock = FixtureClock(initial)
        app = create_app("acceptance", clock=clock)
        self.assertEqual(app.extensions["clock"](), initial)
        clock.advance(timedelta(minutes=30))
        self.assertEqual(app.extensions["clock"](), initial + timedelta(minutes=30))


@unittest.skipUnless(os.getenv("GARDEN_TEST_MYSQL") == "1", "requires isolated MySQL runner")
class MySQLFixturesTests(unittest.TestCase):
    def test_seed_roles_and_rollback(self):
        engine = fixture_engine()
        try:
            with engine.connect() as connection:
                with connection.begin() as transaction:
                    self.assertEqual(
                        connection.execute(text("SELECT COUNT(*) FROM user_account")).scalar_one(),
                        0,
                    )
                    password = seed_accounts(connection)
                    rows = connection.execute(text(
                        "SELECT a.username, a.password_hash, r.role_name FROM user_account a "
                        "JOIN user_role ar ON ar.user_account_id=a.user_account_id "
                        "JOIN role r ON r.role_id=ar.role_id"
                    ))
                    actual = {}
                    for username, hashed, role in rows:
                        actual[username] = role
                        self.assertTrue(check_password_hash(hashed, password))
                    self.assertEqual(actual, FIXTURE_ACCOUNTS)
                    transaction.rollback()
                self.assertEqual(
                    connection.execute(text("SELECT COUNT(*) FROM user_account")).scalar_one(),
                    0,
                )
        finally:
            engine.dispose()

    def test_attachments_are_confined_to_temporary_instance(self):
        directory = Path(os.environ["GARDEN_TEST_ATTACHMENT_DIR"]).resolve()
        self.assertEqual(directory.parent.parent, Path(tempfile.gettempdir()).resolve())
        self.assertTrue(directory.parent.name.startswith("garden_test_"))
        sample = directory / f"{uuid4().hex}.txt"
        sample.write_text("synthetic test data", encoding="utf-8")
        self.assertTrue(sample.is_file())
