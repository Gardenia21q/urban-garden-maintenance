"""Aggregate irrigation use by local start month and facility."""

from datetime import UTC, datetime
import re

from flask import Blueprint, abort, current_app, jsonify, request
from sqlalchemy import text

from .access import FACILITY, require_user
from .accounts import parse_id
from .database import app_database_engine
from .irrigation_logs import SOURCE
from .maintenance_plans import DISTRICT_FILTER, institution_district
from .resource_ledger import LOCAL_TIME

bp = Blueprint("water_reports", __name__)


@bp.get("/api/v1/reports/water-use")
def water_use():
    require_user(FACILITY)
    now = current_app.extensions["clock"]().astimezone(LOCAL_TIME)
    raw = request.args.get("month", now.strftime("%Y-%m"))
    if not re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])", raw):
        abort(422)
    year, month = map(int, raw.split("-"))
    if not 1001 <= year <= 9998:
        abort(422)
    start = datetime(year, month, 1, tzinfo=LOCAL_TIME)
    end = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=LOCAL_TIME)
    params = {"district": institution_district(),
              "start": start.astimezone(UTC).replace(tzinfo=None), "end": end.astimezone(UTC).replace(tzinfo=None)}
    filters = DISTRICT_FILTER
    if "greenSpaceId" in request.args:
        filters += " AND g.green_space_id=:green"
        params["green"] = parse_id(request.args["greenSpaceId"])
    with app_database_engine().connect() as connection:
        rows = connection.execute(text(
            "WITH per_facility AS ("
            "SELECT f.irrigation_facility_id,f.green_space_id,SUM(l.water_volume_m3) AS total,"
            "SUM(CASE WHEN l.water_source_type='RECLAIMED' THEN l.water_volume_m3 ELSE 0 END) AS reclaimed "
            f"{SOURCE} WHERE {filters} AND l.started_at>=:start AND l.started_at<:end "
            "GROUP BY f.irrigation_facility_id,f.green_space_id"
            ") SELECT p.green_space_id,g.name,COUNT(*) AS facility_count,SUM(p.total) AS total,"
            "SUM(p.reclaimed) AS reclaimed FROM per_facility p JOIN green_space g USING (green_space_id) "
            "GROUP BY p.green_space_id,g.name ORDER BY p.green_space_id"
        ), params)
        items = [{
            "greenSpaceId": str(row.green_space_id), "greenSpaceName": row.name, "facilityCount": row.facility_count,
            "totalWaterVolumeM3": f"{row.total:.4f}", "reclaimedWaterVolumeM3": f"{row.reclaimed:.4f}",
            "reclaimedRatio": f"{row.reclaimed / row.total:.4f}" if row.total else None,
        } for row in rows]
    return jsonify(month=raw, items=items)
