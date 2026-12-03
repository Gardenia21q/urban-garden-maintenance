"""Generate reproducible irrigation suggestions and record confirmation."""

from datetime import UTC
from decimal import Decimal, InvalidOperation
import json

from flask import Blueprint, abort, current_app, jsonify, request
from sqlalchemy import text

from .access import FACILITY, require_user
from .accounts import parse_id
from .audit import record_event
from .auth import require_csrf
from .database import app_database_engine
from .irrigation_facilities import require_facility
from .maintenance_plans import DISTRICT_FILTER, institution_district
from .resource_input import choice, fixed

bp = Blueprint("irrigation_suggestions", __name__, url_prefix="/api/v1/irrigation-suggestions")
SOURCE = ("FROM irrigation_suggestion s JOIN irrigation_facility f USING (irrigation_facility_id) "
          "JOIN green_space g USING (green_space_id)")
EXECUTION = ("EXISTS(SELECT 1 FROM irrigation_log l WHERE l.irrigation_suggestion_id=s.irrigation_suggestion_id) "
             "AS is_executed")


def suggestion_time():
    now = current_app.extensions["clock"]().astimezone(UTC)
    return now.replace(microsecond=now.microsecond // 1000 * 1000)


def _threshold(config: str, maximum: Decimal) -> Decimal:
    try:
        value = Decimal(str(current_app.config[config]))
        if not value.is_finite() or not 0 <= value <= maximum or value != value.quantize(Decimal("0.01")):
            abort(503)
        return value
    except InvalidOperation:
        abort(503)


def _suggestion(row):
    return {
        "irrigationSuggestionId": str(row.irrigation_suggestion_id), "irrigationFacilityId": str(row.irrigation_facility_id),
        "generatedAt": row.generated_at.replace(tzinfo=UTC).isoformat(),
        "soilMoistureSummary": row.soil_moisture_summary, "weatherForecastSummary": row.weather_forecast_summary,
        "shouldIrrigate": bool(row.should_irrigate) if row.should_irrigate is not None else None,
        "evaluation": json.loads(row.evaluation_data) if row.evaluation_data is not None else None,
        "confirmedAt": row.confirmed_at.replace(tzinfo=UTC).isoformat() if row.confirmed_at else None,
        "confirmerUserAccountId": str(row.confirmer_user_account_id) if row.confirmer_user_account_id else None,
        "isExecuted": bool(row.is_executed),
    }


@bp.get("")
def list_suggestions():
    require_user(FACILITY)
    params = {"district": institution_district()}
    condition = DISTRICT_FILTER
    if "irrigationFacilityId" in request.args:
        condition += " AND s.irrigation_facility_id=:facility"
        params["facility"] = parse_id(request.args["irrigationFacilityId"])
    try:
        page = int(request.args.get("page", "1"))
        size = int(request.args.get("size", "50"))
    except ValueError:
        abort(422)
    if not 1 <= page <= 2_147_483_647 or not 1 <= size <= 100:
        abort(422)
    with app_database_engine().connect() as connection:
        rows = connection.execute(text(
            f"SELECT s.*, {EXECUTION} {SOURCE} WHERE {condition} "
            "ORDER BY s.irrigation_suggestion_id DESC LIMIT :limit OFFSET :offset"
        ), params | {"limit": size, "offset": (page - 1) * size})
        return jsonify(items=[_suggestion(row) for row in rows], page=page, size=size)


@bp.get("/<identifier>")
def read_suggestion(identifier: str):
    require_user(FACILITY)
    with app_database_engine().connect() as connection:
        row = connection.execute(text(
            f"SELECT s.*, {EXECUTION} {SOURCE} WHERE s.irrigation_suggestion_id=:id AND {DISTRICT_FILTER}"
        ), {"id": parse_id(identifier), "district": institution_district()}).first()
    if row is None:
        abort(404)
    return jsonify(_suggestion(row))


@bp.post("")
def generate_suggestion():
    actor = require_user(FACILITY)
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    if data.keys() != {"irrigationFacilityId", "soilMoisturePct", "forecastRainMm", "inputSource"}:
        abort(422)
    facility = parse_id(data["irrigationFacilityId"])
    soil = fixed(data["soilMoisturePct"], 5, 2, minimum=Decimal(0), maximum=Decimal(100))
    rain = fixed(data["forecastRainMm"], 10, 2, minimum=Decimal(0))
    source = choice(data["inputSource"], ("MANUAL", "SYNTHETIC"))
    soil_threshold = _threshold("GARDEN_IRRIGATION_SOIL_PCT", Decimal(100))
    rain_threshold = _threshold("GARDEN_IRRIGATION_RAIN_MM", Decimal("99999999.99"))
    should_irrigate = soil < soil_threshold and rain < rain_threshold
    evaluation = {"inputSource": source, "soilMoisturePct": f"{soil:.2f}", "forecastRainMm": f"{rain:.2f}",
                  "soilThresholdPct": f"{soil_threshold:.2f}", "rainThresholdMm": f"{rain_threshold:.2f}",
                  "forecastHours": 24}
    when = suggestion_time()
    with app_database_engine().begin() as connection:
        require_facility(connection, facility, lock="FOR SHARE OF f")
        suggestion = connection.execute(text(
            "INSERT INTO irrigation_suggestion(irrigation_facility_id,generated_at,soil_moisture_summary,"
            "weather_forecast_summary,should_irrigate,evaluation_data) "
            "VALUES (:facility,:when,:soil,:rain,:irrigate,:metadata)"
        ), {"facility": facility, "when": when.replace(tzinfo=None), "soil": f"土壤含水率 {soil:.2f}%",
            "rain": f"未来 24 小时预报降雨 {rain:.2f} mm", "irrigate": should_irrigate,
            "metadata": json.dumps(evaluation)}).lastrowid
        record_event(connection, operator_id=int(actor["userAccountId"]), occurred_at=when, action="GENERATE",
                     object_type="irrigation_suggestion", object_id=suggestion, changes={})
    return jsonify(irrigationSuggestionId=str(suggestion), shouldIrrigate=should_irrigate, evaluation=evaluation), 201


@bp.post("/<identifier>/confirm")
def confirm_suggestion(identifier: str):
    actor = require_user(FACILITY)
    require_csrf(request.headers.get("X-CSRF-Token"))
    suggestion = parse_id(identifier)
    actor_id = int(actor["userAccountId"])
    occurred = suggestion_time()
    now = occurred.replace(tzinfo=None)
    with app_database_engine().begin() as connection:
        row = connection.execute(text(
            f"SELECT s.generated_at,s.confirmed_at {SOURCE} "
            f"WHERE s.irrigation_suggestion_id=:id AND {DISTRICT_FILTER} FOR UPDATE OF s"
        ), {"id": suggestion, "district": institution_district()}).first()
        if row is None:
            abort(404)
        if row.confirmed_at is not None or now < row.generated_at:
            abort(409)
        connection.execute(text(
            "UPDATE irrigation_suggestion SET confirmed_at=:time,confirmer_user_account_id=:actor "
            "WHERE irrigation_suggestion_id=:id"
        ), {"time": now, "actor": actor_id, "id": suggestion})
        record_event(connection, operator_id=actor_id, occurred_at=occurred, action="CONFIRM",
                     object_type="irrigation_suggestion", object_id=suggestion, changes={})
    return jsonify(irrigationSuggestionId=identifier, confirmedAt=occurred.isoformat(timespec="milliseconds"))
