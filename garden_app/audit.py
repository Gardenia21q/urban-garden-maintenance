"""Transaction-bound audit events with a limited change summary."""

from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
import json
import re

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Connection

SAFE_FIELDS = {
    "is_enabled", "role_ids", "maintenance_team_id", "review_status",
    "order_status", "acceptance_result", "parent_work_order_id", "publication_status",
    "handling_status", "operating_status", "quantity", "stock_quantity", "growth_status", "prior_growth_status",
    "effect_result", "effect_review_late", "target_type",
}
SAFE_CODES = {
    "PENDING", "APPROVED", "REJECTED", "PENDING_DISPATCH", "DISPATCHED",
    "IN_PROGRESS", "COMPLETED", "ACCEPTED", "VOID", "PASS", "FAIL",
    "UNPUBLISHED", "PUBLISHED", "PROCESSING", "CLOSED", "NORMAL", "FAULT", "DISABLED",
    "GOOD", "FAIR", "WEAK", "ENDANGERED",
    "EFFECTIVE", "PARTIAL", "INEFFECTIVE", "GREEN_SPACE", "ANCIENT_TREE", "FACILITY",
}


def _safe_changes(values: Mapping) -> dict:
    safe = {}
    for field in SAFE_FIELDS.intersection(values):
        value = values[field]
        if value is None or isinstance(value, (int, bool)):
            safe[field] = value
        elif isinstance(value, Decimal) and value.is_finite():
            safe[field] = str(value)
        elif field in {"quantity", "stock_quantity"} and isinstance(value, str):
            if re.fullmatch(r"-?\d{1,16}(?:\.\d{1,8})?", value):
                safe[field] = value
        elif isinstance(value, str) and value in SAFE_CODES:
            safe[field] = value
        elif field == "role_ids" and isinstance(value, (list, tuple)):
            if all(type(role) is int and role > 0 for role in value):
                safe[field] = sorted(set(value))
    return safe


def record_event(
    connection: Connection, *, operator_id: int, occurred_at: datetime,
    action: str, object_type: str, object_id: int, changes: Mapping,
) -> int:
    if not connection.in_transaction():
        raise ValueError("Audit writes require the owning business transaction.")
    if not action.isascii() or not action.replace("_", "").isupper() or len(action) > 24:
        raise ValueError("Invalid audit action code.")
    if not object_type.isascii() or not object_type.replace("_", "").islower() or len(object_type) > 64:
        raise ValueError("Invalid audit object type.")
    if type(object_id) is not int or object_id <= 0 or occurred_at.utcoffset() is None:
        raise ValueError("Audit expects a numeric object ID and a timezone-aware timestamp.")
    result = connection.execute(
        text("INSERT INTO audit_event(operator_user_account_id,occurred_at,action_type,object_type,object_key,change_summary) "
             "VALUES (:operator,:time,:action,:type,:key,:summary)"),
        {
            "operator": operator_id,
            "time": occurred_at.astimezone(UTC).replace(tzinfo=None),
            "action": action, "type": object_type, "key": str(object_id),
            "summary": json.dumps(_safe_changes(changes), ensure_ascii=False, sort_keys=True),
        },
    )
    return result.lastrowid


def read_events(connection: Connection, *, object_type: str, limit: int = 50) -> list[dict]:
    """Return a limited projection for a caller that has already authorized access."""
    return read_events_for_scope(connection, object_types={object_type}, limit=limit)


def read_events_for_scope(connection: Connection, *, object_types: set[str], limit: int = 50) -> list[dict]:
    if not 1 <= limit <= 100:
        raise ValueError("Audit query limit must be in the range 1–100.")
    if not object_types:
        return []
    rows = connection.execute(
        text("SELECT audit_event_id, operator_user_account_id, occurred_at, action_type, object_type, "
             "object_key, change_summary FROM audit_event WHERE object_type IN :types "
             "ORDER BY occurred_at DESC, audit_event_id DESC LIMIT :limit")
        .bindparams(bindparam("types", expanding=True)),
        {"types": sorted(object_types), "limit": limit},
    ).mappings()
    result = []
    for row in rows:
        event = dict(row)
        try:
            changes = json.loads(event.pop("change_summary"))
        except ValueError:
            changes = {}
        event["changes"] = _safe_changes(changes) if isinstance(changes, dict) else {}
        result.append(event)
    return result
