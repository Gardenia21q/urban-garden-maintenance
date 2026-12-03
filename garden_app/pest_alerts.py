"""Manage pest alert rules and save decisions with the matching thresholds."""

from datetime import UTC, datetime
from decimal import Decimal
import json

from flask import Blueprint, abort, current_app, jsonify, request
from sqlalchemy import text
from sqlalchemy.engine import Connection

from .access import ADMIN, require_user
from .accounts import parse_id
from .audit import record_event
from .auth import require_csrf
from .database import app_database_engine
from .resource_input import choice, fixed, unsigned

bp = Blueprint("pest_alert_rules", __name__, url_prefix="/api/v1/pest-alert-rules")
SEVERITIES = ("LIGHT", "MEDIUM", "HEAVY")
FIELDS = {"severityCondition", "areaThresholdM2", "plantCountThreshold", "isEnabled"}


def _rule(row) -> dict:
    return {
        "pestAlertRuleId": str(row.pest_alert_rule_id), "pestSpeciesId": str(row.pest_species_id),
        "severityCondition": row.severity_condition,
        "areaThresholdM2": str(row.area_threshold_m2) if row.area_threshold_m2 is not None else None,
        "plantCountThreshold": row.plant_count_threshold, "isEnabled": bool(row.is_enabled),
    }


def alert_result(matching: list, evaluated_at: datetime) -> dict:
    return {"triggered": bool(matching), "matchedRules": matching,
            "evaluatedAt": evaluated_at.replace(tzinfo=UTC).isoformat(timespec="milliseconds")}


def evaluate_alert(connection: Connection, monitoring_id: int, observation: dict, when: datetime) -> dict:
    if not connection.in_transaction():
        raise ValueError("Alert evaluation requires the transaction saving the observation.")
    rows = connection.execute(text(
        "SELECT * FROM pest_alert_rule WHERE pest_species_id=:pest AND is_enabled=1 "
        "AND (severity_condition IS NULL OR severity_condition=:severity) "
        "AND (area_threshold_m2 IS NULL OR (:area IS NOT NULL AND :area>=area_threshold_m2)) "
        "AND (plant_count_threshold IS NULL OR (:count IS NOT NULL AND :count>=plant_count_threshold)) "
        "ORDER BY pest_alert_rule_id FOR SHARE"
    ), observation)
    matching = [_rule(row) for row in rows]
    evaluated_at = when.astimezone(UTC).replace(tzinfo=None, microsecond=when.microsecond // 1000 * 1000)
    connection.execute(text(
        "INSERT INTO pest_alert_evaluation(pest_monitoring_id,evaluated_at,matching_rules) "
        "VALUES (:id,:now,:rules)"
    ), {"id": monitoring_id, "now": evaluated_at, "rules": json.dumps(matching)})
    return alert_result(matching, evaluated_at)


@bp.get("")
def list_rules():
    require_user(ADMIN)
    raw_pest = request.args.get("pestSpeciesId")
    filters = "WHERE pest_species_id=:pest" if raw_pest is not None else ""
    params = {"pest": parse_id(raw_pest)} if raw_pest is not None else {}
    try:
        page = int(request.args.get("page", "1"))
        size = int(request.args.get("size", "50"))
    except ValueError:
        abort(422)
    if not 1 <= page <= 2_147_483_647 or not 1 <= size <= 100:
        abort(422)
    with app_database_engine().connect() as connection:
        rows = connection.execute(text(
            f"SELECT * FROM pest_alert_rule {filters} ORDER BY pest_alert_rule_id LIMIT :limit OFFSET :offset"
        ), params | {"limit": size, "offset": (page - 1) * size})
        return jsonify(items=[_rule(row) for row in rows], page=page, size=size)


@bp.post("")
@bp.patch("/<identifier>")
def save_rule(identifier: str | None = None):
    actor = require_user(ADMIN)
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    new = identifier is None
    if not data or data.keys() - (FIELDS | ({"pestSpeciesId"} if new else set())):
        abort(422)
    area = data.get("areaThresholdM2")
    count = data.get("plantCountThreshold")
    severity = data.get("severityCondition")
    changes = {}
    if "areaThresholdM2" in data:
        changes["area_threshold_m2"] = fixed(area, 12, 2, minimum=Decimal(0)) if area is not None else None
    if "plantCountThreshold" in data:
        changes["plant_count_threshold"] = unsigned(count, 2**32 - 1) if count is not None else None
    if "severityCondition" in data:
        changes["severity_condition"] = choice(severity, SEVERITIES) if severity is not None else None
    if "isEnabled" in data:
        if type(data["isEnabled"]) is not bool:
            abort(422)
        changes["is_enabled"] = data["isEnabled"]
    with app_database_engine().begin() as connection:
        if new:
            pest = parse_id(data.get("pestSpeciesId"))
            if connection.execute(text("SELECT 1 FROM pest_species WHERE pest_species_id=:pest FOR SHARE"),
                                  {"pest": pest}).first() is None:
                abort(422)
            values = {"pest": pest, "severity_condition": None, "area_threshold_m2": None,
                      "plant_count_threshold": None, "is_enabled": True} | changes
        else:
            rule_id = parse_id(identifier)
            row = connection.execute(text(
                "SELECT * FROM pest_alert_rule WHERE pest_alert_rule_id=:id FOR UPDATE"
            ), {"id": rule_id}).mappings().first()
            if row is None:
                abort(404)
            values = dict(row) | changes | {"id": rule_id}
        if values["is_enabled"] and all(values[field] is None for field in
                                       ("severity_condition", "area_threshold_m2", "plant_count_threshold")):
            abort(422)
        if new:
            rule_id = connection.execute(text(
                "INSERT INTO pest_alert_rule(pest_species_id,severity_condition,area_threshold_m2,"
                "plant_count_threshold,is_enabled) VALUES (:pest,:severity_condition,:area_threshold_m2,"
                ":plant_count_threshold,:is_enabled)"
            ), values).lastrowid
        else:
            connection.execute(text(
                "UPDATE pest_alert_rule SET severity_condition=:severity_condition,area_threshold_m2=:area_threshold_m2,"
                "plant_count_threshold=:plant_count_threshold,is_enabled=:is_enabled WHERE pest_alert_rule_id=:id"
            ), values)
        record_event(connection, operator_id=int(actor["userAccountId"]), occurred_at=current_app.extensions["clock"](),
                     action="CREATE" if new else "UPDATE", object_type="pest_alert_rule", object_id=rule_id,
                     changes={"is_enabled": bool(values["is_enabled"])})
    return jsonify(pestAlertRuleId=str(rule_id)), 201 if new else 200
