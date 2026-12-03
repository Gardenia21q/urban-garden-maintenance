"""Record actual irrigation with an optional eligible source suggestion."""

from datetime import UTC
from decimal import Decimal

from flask import Blueprint, abort, g, jsonify, request
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from .access import FACILITY, require_user
from .accounts import parse_id
from .audit import record_event
from .auth import require_csrf
from .database import app_database_engine
from .irrigation_facilities import require_facility
from .irrigation_suggestions import SOURCE as SUGGESTION_SOURCE, suggestion_time
from .maintenance_plans import DISTRICT_FILTER, institution_district
from .resource_input import choice, fixed, required_text, timestamp

bp = Blueprint("irrigation_logs", __name__, url_prefix="/api/v1/irrigation-logs")
WATER_SOURCES = ("TAP", "RECLAIMED", "RAIN")
SOURCE = ("FROM irrigation_log l JOIN irrigation_facility f USING (irrigation_facility_id) "
          "JOIN green_space g USING (green_space_id)")


@bp.get("")
def list_logs():
    require_user(FACILITY)
    scope = DISTRICT_FILTER
    params = {"district": institution_district()}
    if "irrigationFacilityId" in request.args:
        scope += " AND l.irrigation_facility_id=:facility"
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
            f"SELECT l.* {SOURCE} WHERE {scope} ORDER BY l.started_at DESC,l.irrigation_log_id DESC "
            "LIMIT :limit OFFSET :offset"
        ), params | {"limit": size, "offset": (page - 1) * size})
        items = [{
            "irrigationLogId": str(row.irrigation_log_id), "irrigationFacilityId": str(row.irrigation_facility_id),
            "irrigationSuggestionId": str(row.irrigation_suggestion_id) if row.irrigation_suggestion_id else None,
            "startedAt": row.started_at.replace(tzinfo=UTC).isoformat(), "endedAt": row.ended_at.replace(tzinfo=UTC).isoformat(),
            "irrigationMethod": row.irrigation_method, "waterVolumeM3": str(row.water_volume_m3),
            "waterSourceType": row.water_source_type, "operatorUserAccountId": str(row.operator_user_account_id),
        } for row in rows]
    return jsonify(items=items, page=page, size=size)


@bp.post("")
def record_log():
    operator = require_user(FACILITY)
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    required = {"irrigationFacilityId", "startedAt", "endedAt", "irrigationMethod", "waterSourceType", "waterVolumeM3"}
    if not required <= data.keys() or data.keys() - (required | {"irrigationSuggestionId"}):
        abort(422)
    facility = parse_id(data["irrigationFacilityId"])
    suggestion = parse_id(data["irrigationSuggestionId"]) if data.get("irrigationSuggestionId") is not None else None
    when = suggestion_time()
    start, end = timestamp(data["startedAt"]), timestamp(data["endedAt"])
    if start.year < 1000 or not start <= end <= when.replace(tzinfo=None):
        abort(422)
    actor = int(operator["userAccountId"])
    params = {
        "facility": facility, "suggestion": suggestion, "start": start, "end": end, "actor": actor,
        "method": required_text(data["irrigationMethod"], 24),
        "source": choice(data["waterSourceType"], WATER_SOURCES),
        "volume": fixed(data["waterVolumeM3"], 12, 4, minimum=Decimal(0)),
    }
    try:
        with app_database_engine().begin() as connection:
            facility_row = require_facility(connection, facility, lock="FOR SHARE OF f")
            if start < facility_row.commissioned_at:
                abort(422)
            if suggestion is not None:
                row = connection.execute(text(
                    f"SELECT s.irrigation_facility_id,s.confirmed_at,s.should_irrigate {SUGGESTION_SOURCE} "
                    f"WHERE s.irrigation_suggestion_id=:suggestion AND {DISTRICT_FILTER} FOR UPDATE OF s"
                ), {"suggestion": suggestion, "district": institution_district()}).first()
                if row is None:
                    abort(404)
                if row.irrigation_facility_id != facility:
                    return jsonify(code="SUGGESTION_FACILITY_MISMATCH", message="建议与实际用水须属于同一设施。",
                                   requestId=g.request_id), 422
                if row.confirmed_at is None or row.should_irrigate != 1 or start < row.confirmed_at:
                    abort(409)
            log = connection.execute(text(
                "INSERT INTO irrigation_log(irrigation_facility_id,irrigation_suggestion_id,started_at,ended_at,"
                "irrigation_method,water_source_type,water_volume_m3,operator_user_account_id) "
                "VALUES (:facility,:suggestion,:start,:end,:method,:source,:volume,:actor)"
            ), params).lastrowid
            record_event(connection, operator_id=actor, occurred_at=when, action="CREATE", object_type="irrigation_log",
                         object_id=log, changes={"quantity": params["volume"]})
    except IntegrityError as error:
        if error.orig.args[0] != 1062:
            raise
        abort(409)
    return jsonify(irrigationLogId=str(log), irrigationFacilityId=str(facility),
                   waterVolumeM3=f"{params['volume']:.4f}"), 201
