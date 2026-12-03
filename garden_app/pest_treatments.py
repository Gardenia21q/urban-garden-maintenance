"""Record field treatment and its transaction-bound inventory consumption."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
import json

from flask import Blueprint, abort, current_app, jsonify, request
from sqlalchemy import text
from sqlalchemy.engine import Connection

from .access import PEST, require_user
from .accounts import parse_id
from .audit import record_event
from .auth import require_csrf
from .database import app_database_engine
from .inventory import MIN_QUANTITY, change_stock
from .maintenance_plans import DISTRICT_FILTER, institution_district
from .resource_ledger import LOCAL_TIME
from .resource_input import choice, fixed, required_text, timestamp, unsigned

bp = Blueprint("pest_treatments", __name__, url_prefix="/api/v1")
KINDS = ("BIOLOGICAL", "CHEMICAL", "PHYSICAL")
MONITORING_SOURCE = "FROM pest_monitoring m JOIN green_space g USING (green_space_id)"


def _safety_value(value):
    return unsigned(value, 65535) if value is not None else None


def _read_monitoring(connection: Connection, identifier: int, *, lock: bool = False):
    row = connection.execute(text(
        f"SELECT m.pest_monitoring_id,m.green_space_id,m.observed_at {MONITORING_SOURCE} "
        f"WHERE m.pest_monitoring_id=:id AND {DISTRICT_FILTER}" + (" FOR SHARE OF m" if lock else "")
    ), {"id": identifier, "district": institution_district()}).first()
    if row is None:
        abort(404)
    return row


def _repeat_warning(connection: Connection, *, green: int, pesticide: int, performed_at: datetime) -> dict:
    try:
        days = int(current_app.config["GARDEN_REPEAT_PESTICIDE_DAYS"])
    except ValueError:
        abort(503)
    if not 1 <= days <= 3650:
        abort(503)
    lower_bound = max(datetime(1000, 1, 1), performed_at - timedelta(days=days))
    row = connection.execute(text(
        "SELECT t.pest_treatment_id,t.performed_at FROM pest_treatment t JOIN pest_monitoring m USING (pest_monitoring_id) "
        "WHERE t.pesticide_id=:drug AND m.green_space_id=:green AND t.dose_quantity IS NOT NULL "
        "AND t.performed_at>=:lower AND t.performed_at<=:performed "
        "ORDER BY t.performed_at DESC,t.pest_treatment_id DESC LIMIT 1 FOR SHARE OF t"
    ), {"green": green, "drug": pesticide, "lower": lower_bound, "performed": performed_at}).first()
    return {"windowDays": days, "triggered": row is not None,
            "previousTreatmentId": str(row.pest_treatment_id) if row else None,
            "previousPerformedAt": row.performed_at.replace(tzinfo=UTC).isoformat() if row else None}


@bp.get("/pest-monitoring/<identifier>/treatments")
def list_treatments(identifier: str):
    require_user(PEST)
    monitoring = parse_id(identifier)
    with app_database_engine().connect() as connection:
        _read_monitoring(connection, monitoring)
        rows = connection.execute(text(
            "SELECT * FROM pest_treatment WHERE pest_monitoring_id=:id "
            "ORDER BY performed_at DESC,pest_treatment_id DESC"
        ), {"id": monitoring})
        items = [{
            "pestTreatmentId": str(row.pest_treatment_id), "treatmentType": row.treatment_type,
            "pesticideId": str(row.pesticide_id) if row.pesticide_id is not None else None,
            "doseQuantity": str(row.dose_quantity) if row.dose_quantity is not None else None,
            "dilutionRatio": str(row.dilution_ratio) if row.dilution_ratio is not None else None,
            "performedAt": row.performed_at.replace(tzinfo=UTC).isoformat(),
            "treatmentUnitName": row.treatment_unit_name, "safetyIntervalDays": row.safety_interval_days,
            "treatmentPlan": row.treatment_plan,
            "repeatWarning": json.loads(row.repeat_warning) if row.repeat_warning is not None else None,
            "effectResult": row.effect_result,
            "effectReviewedAt": row.effect_reviewed_at.replace(tzinfo=UTC).isoformat() if row.effect_reviewed_at else None,
            "effectReviewedBy": str(row.effect_reviewed_by) if row.effect_reviewed_by is not None else None,
            "effectReviewLate": bool(row.effect_review_late) if row.effect_review_late is not None else None,
        } for row in rows]
    return jsonify(items=items)


@bp.post("/pest-monitoring/<identifier>/treatments")
def create_treatment(identifier: str):
    actor = require_user(PEST)
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    required = {"treatmentType", "performedAt", "treatmentUnitName", "treatmentPlan"}
    if not required <= data.keys() or data.keys() - (
        required | {"pesticideId", "doseQuantity", "dilutionRatio", "safetyIntervalDays"}
    ):
        abort(422)
    kind = choice(data["treatmentType"], KINDS)
    if kind == "CHEMICAL" and any(data.get(field) is None for field in ("pesticideId", "doseQuantity", "safetyIntervalDays")):
        abort(422)
    pesticide = parse_id(data["pesticideId"]) if data.get("pesticideId") is not None else None
    dose = fixed(data["doseQuantity"], 12, 4, minimum=MIN_QUANTITY) if data.get("doseQuantity") is not None else None
    dilution = data.get("dilutionRatio")
    if (pesticide is None) != (dose is None) or (dilution is not None and pesticide is None):
        abort(422)
    occurred = current_app.extensions["clock"]().astimezone(UTC)
    performed = timestamp(data["performedAt"])
    if performed.year < 1000 or performed > occurred.replace(tzinfo=None):
        abort(422)
    actor_id = int(actor["userAccountId"])
    monitoring = parse_id(identifier)
    values = {
        "monitoring": monitoring, "kind": kind, "drug": pesticide, "dose": dose, "performed": performed,
        "dilution": fixed(dilution, 12, 6, minimum=Decimal("0.000001")) if dilution is not None else None,
        "unit": required_text(data["treatmentUnitName"], 120), "plan": required_text(data["treatmentPlan"], 16000),
        "safety": _safety_value(data.get("safetyIntervalDays")),
    }
    movement, warning = None, None
    with app_database_engine().begin() as connection:
        observation = _read_monitoring(connection, monitoring, lock=True)
        if performed < observation.observed_at:
            abort(422)
        if pesticide is not None:
            movement, _ = change_stock(connection, item_type="pesticide", item_id=pesticide, delta=-dose,
                                       reason="防治作业领用", actor_id=actor_id, occurred=occurred)
            warning = _repeat_warning(connection, green=observation.green_space_id, pesticide=pesticide,
                                      performed_at=performed)
        treatment = connection.execute(text(
            "INSERT INTO pest_treatment(pest_monitoring_id,treatment_type,pesticide_id,dose_quantity,dilution_ratio,"
            "performed_at,treatment_unit_name,safety_interval_days,treatment_plan,repeat_warning) "
            "VALUES (:monitoring,:kind,:drug,:dose,:dilution,:performed,:unit,:safety,:plan,:warning)"
        ), values | {"warning": json.dumps(warning) if warning is not None else None}).lastrowid
        if movement is not None:
            connection.execute(text(
                "UPDATE inventory_movement SET pest_treatment_id=:treatment WHERE inventory_movement_id=:movement"
            ), {"treatment": treatment, "movement": movement})
        record_event(connection, operator_id=actor_id, occurred_at=occurred, action="CREATE",
                     object_type="pest_treatment", object_id=treatment, changes={})
    return jsonify(pestTreatmentId=str(treatment), repeatWarning=warning), 201


@bp.post("/pest-treatments/<identifier>/effect-review")
def review_effect(identifier: str):
    actor = require_user(PEST)
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    if data.keys() != {"effectResult"}:
        abort(422)
    decision = choice(data["effectResult"], ("EFFECTIVE", "PARTIAL", "INEFFECTIVE"))
    actor_id = int(actor["userAccountId"])
    treatment = parse_id(identifier)
    when = current_app.extensions["clock"]().astimezone(UTC)
    with app_database_engine().begin() as connection:
        row = connection.execute(text(
            "SELECT t.performed_at,t.effect_result,t.effect_reviewed_at FROM pest_treatment t "
            "JOIN pest_monitoring m USING (pest_monitoring_id) JOIN green_space g USING (green_space_id) "
            f"WHERE t.pest_treatment_id=:id AND {DISTRICT_FILTER} FOR UPDATE OF t"
        ), {"id": treatment, "district": institution_district()}).first()
        if row is None:
            abort(404)
        if row.effect_result is not None or row.effect_reviewed_at is not None:
            abort(409)
        performed_day = row.performed_at.replace(tzinfo=UTC).astimezone(LOCAL_TIME).date()
        days_elapsed = (when.astimezone(LOCAL_TIME).date() - performed_day).days
        if days_elapsed < 7:
            abort(409)
        late = days_elapsed > 15
        connection.execute(text(
            "UPDATE pest_treatment SET effect_result=:decision,effect_reviewed_at=:time,"
            "effect_reviewed_by=:actor,effect_review_late=:late WHERE pest_treatment_id=:id"
        ), {"id": treatment, "decision": decision, "time": when.replace(tzinfo=None), "actor": actor_id, "late": late})
        record_event(connection, operator_id=actor_id, occurred_at=when, action="REVIEW_EFFECT",
                     object_type="pest_treatment", object_id=treatment,
                     changes={"effect_result": decision, "effect_review_late": late})
    return jsonify(pestTreatmentId=identifier, effectResult=decision, effectReviewLate=late)
