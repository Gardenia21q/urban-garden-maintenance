"""Report in-district pest observations and bind their supporting photos."""

from datetime import UTC
from decimal import Decimal
import json

from flask import Blueprint, abort, current_app, g, jsonify, request
from sqlalchemy import text

from .access import PEST, require_user
from .accounts import parse_id
from .attachments import claim_attachment
from .audit import record_event
from .auth import require_csrf
from .database import app_database_engine
from .maintenance_plans import DISTRICT_FILTER, institution_district
from .pest_alerts import SEVERITIES, alert_result, evaluate_alert
from .resource_input import choice, fixed, timestamp, unsigned

bp = Blueprint("pest_monitoring", __name__, url_prefix="/api/v1/pest-monitoring")
SOURCE = (
    "FROM pest_monitoring m JOIN green_space g USING (green_space_id) LEFT JOIN attachment a "
    "ON a.pest_monitoring_id=m.pest_monitoring_id AND a.attachment_id=m.image_path "
    "LEFT JOIN pest_alert_evaluation e ON e.pest_monitoring_id=m.pest_monitoring_id"
)


def _serialize(row) -> dict:
    return {
        "pestMonitoringId": str(row.pest_monitoring_id), "greenSpaceId": str(row.green_space_id),
        "plantSpeciesId": str(row.plant_species_id), "pestSpeciesId": str(row.pest_species_id),
        "affectedAreaM2": str(row.affected_area_m2) if row.affected_area_m2 is not None else None,
        "affectedPlantCount": row.affected_plant_count, "severity": row.severity,
        "observedAt": row.observed_at.replace(tzinfo=UTC).isoformat(), "reviewStatus": row.review_status,
        "observerUserAccountId": str(row.observer_user_account_id), "attachmentId": row.attachment_id,
        "reviewerUserAccountId": str(row.reviewer_user_account_id) if row.reviewer_user_account_id else None,
        "reviewedAt": row.reviewed_at.replace(tzinfo=UTC).isoformat() if row.reviewed_at else None,
        "alert": alert_result(json.loads(row.matching_rules), row.evaluated_at) if row.evaluated_at else None,
    }


@bp.get("")
def list_monitoring():
    require_user(PEST)
    filters = [DISTRICT_FILTER]
    values = {"district": institution_district()}
    for key, column in (("greenSpaceId", "green_space_id"), ("pestSpeciesId", "pest_species_id")):
        if key in request.args:
            filters.append(f"m.{column}=:{column}")
            values[column] = parse_id(request.args[key])
    try:
        page = int(request.args.get("page", "1"))
        size = int(request.args.get("size", "50"))
    except ValueError:
        abort(422)
    if not 1 <= page <= 2_147_483_647 or not 1 <= size <= 100:
        abort(422)
    with app_database_engine().connect() as connection:
        rows = connection.execute(text(
            f"SELECT m.*,a.attachment_id,e.matching_rules,e.evaluated_at {SOURCE} WHERE {' AND '.join(filters)} "
            "ORDER BY m.observed_at DESC,m.pest_monitoring_id DESC LIMIT :limit OFFSET :offset"
        ), values | {"limit": size, "offset": (page - 1) * size})
        return jsonify(items=[_serialize(row) for row in rows], page=page, size=size)


@bp.get("/<identifier>")
def get_monitoring(identifier: str):
    require_user(PEST)
    with app_database_engine().connect() as connection:
        row = connection.execute(text(
            f"SELECT m.*,a.attachment_id,e.matching_rules,e.evaluated_at {SOURCE} "
            f"WHERE m.pest_monitoring_id=:id AND {DISTRICT_FILTER}"
        ), {"id": parse_id(identifier), "district": institution_district()}).first()
    if row is None:
        abort(404)
    return jsonify(_serialize(row))


@bp.post("")
def create_monitoring():
    actor = require_user(PEST)
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    fields = {"greenSpaceId", "plantSpeciesId", "pestSpeciesId", "severity", "observedAt"}
    if not fields <= data.keys() or data.keys() - (fields | {"attachmentId", "affectedAreaM2", "affectedPlantCount"}):
        abort(422)
    area, count, attachment = data.get("affectedAreaM2"), data.get("affectedPlantCount"), data.get("attachmentId")
    if area is None and count is None:
        return jsonify(code="MEASUREMENT_REQUIRED", message="请填写发生面积或受害株数。", requestId=g.request_id), 422
    if attachment is not None and not isinstance(attachment, str):
        abort(422)
    occurred = current_app.extensions["clock"]().astimezone(UTC)
    observed = timestamp(data["observedAt"])
    if observed.year < 1000 or observed > occurred.replace(tzinfo=None):
        abort(422)
    actor_id = int(actor["userAccountId"])
    values = {
        "green": parse_id(data["greenSpaceId"]), "plant": parse_id(data["plantSpeciesId"]),
        "pest": parse_id(data["pestSpeciesId"]), "district": institution_district(),
        "severity": choice(data["severity"], SEVERITIES), "observed": observed, "actor": actor_id,
        "area": fixed(area, 12, 2, minimum=Decimal(0)) if area is not None else None,
        "count": unsigned(count, 2**32 - 1) if count is not None else None, "image": attachment,
    }
    with app_database_engine().begin() as connection:
        if connection.execute(text(
            "SELECT 1 FROM green_space g CROSS JOIN plant_species s CROSS JOIN pest_species p "
            f"WHERE g.green_space_id=:green AND s.plant_species_id=:plant AND p.pest_species_id=:pest "
            f"AND {DISTRICT_FILTER} FOR SHARE"
        ), values).first() is None:
            abort(422)
        identifier = connection.execute(text(
            "INSERT INTO pest_monitoring(green_space_id,plant_species_id,pest_species_id,affected_area_m2,"
            "affected_plant_count,severity,observed_at,observer_user_account_id,image_path) "
            "VALUES (:green,:plant,:pest,:area,:count,:severity,:observed,:actor,:image)"
        ), values).lastrowid
        if attachment is not None:
            claim_attachment(connection, identifier=attachment, context="pest_monitoring", record_id=identifier, user=actor)
        alert = evaluate_alert(connection, identifier, values, occurred)
        record_event(connection, operator_id=actor_id, occurred_at=occurred, action="CREATE",
                     object_type="pest_monitoring", object_id=identifier, changes={"review_status": "PENDING"})
    return jsonify(pestMonitoringId=str(identifier), reviewStatus="PENDING", alert=alert), 201


@bp.post("/<identifier>/review")
def review_monitoring(identifier: str):
    actor = require_user(PEST)
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    if data.keys() != {"reviewStatus"}:
        abort(422)
    decision = choice(data["reviewStatus"], ("APPROVED", "REJECTED"))
    record = parse_id(identifier)
    actor_id = int(actor["userAccountId"])
    when = current_app.extensions["clock"]().astimezone(UTC)
    now = when.replace(tzinfo=None, microsecond=when.microsecond // 1000 * 1000)
    with app_database_engine().begin() as connection:
        row = connection.execute(text(
            "SELECT m.review_status,m.observer_user_account_id,m.observed_at "
            "FROM pest_monitoring m JOIN green_space g USING (green_space_id) "
            f"WHERE m.pest_monitoring_id=:id AND {DISTRICT_FILTER} FOR UPDATE OF m"
        ), {"id": record, "district": institution_district()}).first()
        if row is None:
            abort(404)
        if row.observer_user_account_id == actor_id:
            return jsonify(code="SELF_REVIEW_FORBIDDEN", message="上报人不能审核自己的监测记录。",
                           requestId=g.request_id), 403
        if row.review_status != "PENDING" or now < row.observed_at:
            abort(409)
        connection.execute(text(
            "UPDATE pest_monitoring SET review_status=:status,reviewer_user_account_id=:actor,reviewed_at=:now "
            "WHERE pest_monitoring_id=:id"
        ), {"id": record, "actor": actor_id, "status": decision, "now": now})
        record_event(connection, operator_id=actor_id, occurred_at=when, action="REVIEW",
                     object_type="pest_monitoring", object_id=record, changes={"review_status": decision})
    return jsonify(pestMonitoringId=identifier, reviewStatus=decision)
