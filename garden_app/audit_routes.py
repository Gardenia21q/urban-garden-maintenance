"""Authorize and expose audit records using the confirmed single-city scope."""

from datetime import UTC

from flask import Blueprint, abort, jsonify, request

from .access import ADMIN, INSTITUTION, require_user
from .audit import read_events_for_scope
from .database import app_database_engine

bp = Blueprint("audit", __name__)
ACCOUNT_TYPES = {"user_account", "user_role", "role"}
BUSINESS_TYPES = {
    "green_space", "green_space_change", "ancient_tree", "planting_configuration", "tree_rejuvenation",
    "maintenance_plan", "work_order", "work_log", "material_usage", "inventory",
    "pest_monitoring", "pest_alert_rule", "pest_treatment", "irrigation_facility",
    "irrigation_suggestion", "irrigation_log", "facility_inspection",
    "adoption_target", "adoption_application", "adoption_agreement", "fulfillment_log",
    "public_feedback", "feedback_handling_log",
    "maintenance_unit", "maintenance_team", "plant_species", "pest_species", "material", "pesticide",
    "resource_ledger_snapshot",
}


@bp.get("/api/v1/admin/audit-events")
def audit_events():
    identity = require_user(ADMIN, INSTITUTION)
    allowed = set()
    if ADMIN in identity["roles"]:
        allowed.update(ACCOUNT_TYPES)
    if INSTITUTION in identity["roles"]:
        allowed.update(BUSINESS_TYPES)
    requested = request.args.get("objectType")
    if requested is not None:
        if requested not in allowed:
            abort(403)
        allowed = {requested}
    try:
        limit = int(request.args.get("limit", "50"))
    except ValueError:
        abort(422)
    if not 1 <= limit <= 100:
        abort(422)
    with app_database_engine().connect() as connection:
        records = read_events_for_scope(connection, object_types=allowed, limit=limit)
    response = jsonify(items=[{
        "auditEventId": str(record["audit_event_id"]),
        "operatorUserAccountId": str(record["operator_user_account_id"]),
        "occurredAt": record["occurred_at"].replace(tzinfo=UTC).isoformat(),
        "actionType": record["action_type"],
        "objectType": record["object_type"],
        "objectKey": record["object_key"],
        "changes": record["changes"],
    } for record in records])
    response.headers["Cache-Control"] = "no-store"
    return response
