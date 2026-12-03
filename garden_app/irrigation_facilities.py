"""Create and read district-scoped irrigation facilities."""

from datetime import UTC
from decimal import Decimal

from flask import Blueprint, abort, current_app, jsonify, request
from sqlalchemy import text
from sqlalchemy.engine import Connection

from .access import FACILITY, require_user
from .accounts import parse_id
from .audit import record_event
from .auth import require_csrf
from .database import app_database_engine
from .maintenance_plans import DISTRICT_FILTER, institution_district
from .resource_input import choice, fixed, timestamp

bp = Blueprint("irrigation_facilities", __name__, url_prefix="/api/v1/irrigation-facilities")
TYPES = ("SPRINKLER", "DRIP", "INTAKE", "RESERVOIR", "PUMP")
STATUSES = ("NORMAL", "FAULT", "DISABLED")
SOURCE = "FROM irrigation_facility f JOIN green_space g USING (green_space_id)"


def require_facility(connection: Connection, identifier: int, *, lock: str = ""):
    row = connection.execute(text(
        f"SELECT f.* {SOURCE} WHERE f.irrigation_facility_id=:id AND {DISTRICT_FILTER} {lock}"
    ), {"id": identifier, "district": institution_district()}).first()
    if row is None:
        abort(404)
    return row


def _output(row):
    return {"irrigationFacilityId": str(row.irrigation_facility_id), "greenSpaceId": str(row.green_space_id),
            "facilityType": row.facility_type, "coverageAreaM2": str(row.coverage_area_m2),
            "commissionedAt": row.commissioned_at.replace(tzinfo=UTC).isoformat(),
            "operatingStatus": row.operating_status}


@bp.get("")
def list_facilities():
    require_user(FACILITY)
    params = {"district": institution_district()}
    conditions = [DISTRICT_FILTER]
    for key, column, allowed in (("facilityType", "facility_type", TYPES),
                                 ("operatingStatus", "operating_status", STATUSES)):
        if key in request.args:
            conditions.append(f"f.{column}=:{column}")
            params[column] = choice(request.args[key], allowed)
    if "greenSpaceId" in request.args:
        conditions.append("f.green_space_id=:green")
        params["green"] = parse_id(request.args["greenSpaceId"])
    try:
        page = int(request.args.get("page", "1"))
        size = int(request.args.get("size", "50"))
    except ValueError:
        abort(422)
    if not 1 <= page <= 2_147_483_647 or not 1 <= size <= 100:
        abort(422)
    with app_database_engine().connect() as connection:
        rows = connection.execute(text(
            f"SELECT f.* {SOURCE} WHERE {' AND '.join(conditions)} "
            "ORDER BY f.irrigation_facility_id LIMIT :limit OFFSET :offset"
        ), params | {"limit": size, "offset": (page - 1) * size})
        return jsonify(items=[_output(row) for row in rows], page=page, size=size)


@bp.get("/<identifier>")
def read_facility(identifier: str):
    require_user(FACILITY)
    with app_database_engine().connect() as connection:
        row = require_facility(connection, parse_id(identifier))
    return jsonify(_output(row))


@bp.post("")
def create_facility():
    actor = require_user(FACILITY)
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    required = {"greenSpaceId", "facilityType", "coverageAreaM2", "commissionedAt"}
    if not required <= data.keys() or data.keys() - (required | {"operatingStatus"}):
        abort(422)
    when = current_app.extensions["clock"]().astimezone(UTC)
    commissioned = timestamp(data["commissionedAt"])
    if commissioned.year < 1000 or commissioned > when.replace(tzinfo=None):
        abort(422)
    values = {
        "green": parse_id(data["greenSpaceId"]), "district": institution_district(),
        "type": choice(data["facilityType"], TYPES), "commissioned": commissioned,
        "area": fixed(data["coverageAreaM2"], 12, 2, minimum=Decimal(0)),
        "status": choice(data.get("operatingStatus", "NORMAL"), STATUSES),
    }
    with app_database_engine().begin() as connection:
        if connection.execute(text(
            f"SELECT 1 FROM green_space g WHERE g.green_space_id=:green AND {DISTRICT_FILTER} FOR SHARE"
        ), values).first() is None:
            abort(422)
        facility = connection.execute(text(
            "INSERT INTO irrigation_facility(green_space_id,facility_type,coverage_area_m2,commissioned_at,"
            "operating_status) VALUES (:green,:type,:area,:commissioned,:status)"
        ), values).lastrowid
        record_event(connection, operator_id=int(actor["userAccountId"]), occurred_at=when, action="CREATE",
                     object_type="irrigation_facility", object_id=facility, changes={"operating_status": values["status"]})
    return jsonify(irrigationFacilityId=str(facility), operatingStatus=values["status"]), 201
