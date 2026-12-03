"""T-AUTH-02 audit persistence, sanitization and rollback."""

from datetime import UTC, datetime
from decimal import Decimal
import os
import unittest

from sqlalchemy import text

from garden_app.audit import read_events, record_event
from tests.fixtures import fixture_engine, seed_accounts


@unittest.skipUnless(os.getenv("GARDEN_TEST_MYSQL") == "1", "requires isolated MySQL runner")
class AuditTests(unittest.TestCase):
    def test_audit_is_written_and_rolled_back_with_business_transaction(self):
        engine = fixture_engine()
        self.addCleanup(engine.dispose)
        now = datetime(2026, 12, 2, tzinfo=UTC)
        with engine.connect() as connection:
            with connection.begin() as transaction:
                seed_accounts(connection)
                account = connection.execute(
                    text("SELECT user_account_id FROM user_account WHERE username='test_admin'")
                ).scalar_one()
                connection.execute(
                    text("UPDATE user_account SET is_enabled=0 WHERE user_account_id=:id"),
                    {"id": account},
                )
                record_event(
                    connection, operator_id=account, occurred_at=now, action="DISABLE",
                    object_type="user_account", object_id=account,
                    changes={
                        "is_enabled": False, "role_ids": [2, 1, 2], "password": "private-value",
                        "contact_info": "private-phone", "session_token": "private-token",
                    },
                )
                events = read_events(connection, object_type="user_account")
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0]["operator_user_account_id"], account)
                self.assertEqual(events[0]["object_key"], str(account))
                self.assertEqual(events[0]["changes"], {"is_enabled": False, "role_ids": [1, 2]})
                record = connection.execute(text("SELECT change_summary FROM audit_event")).scalar_one()
                self.assertNotIn("private-", record)
                transaction.rollback()
            self.assertEqual(connection.execute(text("SELECT COUNT(*) FROM audit_event")).scalar_one(), 0)
            self.assertEqual(connection.execute(text("SELECT COUNT(*) FROM user_account")).scalar_one(), 0)

    def test_committed_audit_has_actor_time_object_and_action(self):
        engine = fixture_engine()
        self.addCleanup(engine.dispose)
        with engine.begin() as connection:
            seed_accounts(connection)
            account = connection.execute(
                text("SELECT user_account_id FROM user_account WHERE username='test_admin'")
            ).scalar_one()
        try:
            at = datetime(2026, 12, 2, 7, 0, tzinfo=UTC)
            with engine.begin() as connection:
                record_event(connection, operator_id=account, occurred_at=at,
                             action="UPDATE", object_type="work_order", object_id=10,
                             changes={"order_status": "COMPLETED", "quantity": Decimal("2.5")})
            with engine.connect() as connection:
                event = read_events(connection, object_type="work_order")[0]
                self.assertEqual(event["occurred_at"], at.replace(tzinfo=None))
                self.assertEqual(event["action_type"], "UPDATE")
                self.assertEqual(event["object_key"], "10")
                self.assertEqual(event["changes"], {"order_status": "COMPLETED", "quantity": "2.5"})
        finally:
            with engine.begin() as connection:
                for name in ("audit_event", "user_role", "user_account"):
                    connection.exec_driver_sql(f"DELETE FROM {name}")
