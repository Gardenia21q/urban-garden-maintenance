"""Annual approved observations and independent treatment outcome totals."""

from datetime import UTC, datetime

from flask import Blueprint, abort, current_app, jsonify, request
from sqlalchemy import text

from .access import PEST, require_user
from .accounts import parse_id
from .database import app_database_engine
from .maintenance_plans import DISTRICT_FILTER, institution_district
from .resource_ledger import LOCAL_TIME

bp = Blueprint("pest_trends", __name__)


@bp.get("/api/v1/reports/pest-trends")
def trends():
    require_user(PEST)
    year_input = request.args.get("year")
    if year_input is None:
        year = current_app.extensions["clock"]().astimezone(LOCAL_TIME).year
    else:
        if len(year_input) != 4 or not year_input.isascii() or not year_input.isdecimal():
            abort(422)
        year = int(year_input)
    if not 1001 <= year <= 9998:
        abort(422)
    start = datetime(year, 1, 1, tzinfo=LOCAL_TIME).astimezone(UTC).replace(tzinfo=None)
    end = datetime(year + 1, 1, 1, tzinfo=LOCAL_TIME).astimezone(UTC).replace(tzinfo=None)
    conditions = [DISTRICT_FILTER]
    values = {"district": institution_district(), "period_start": start, "period_end": end}
    for key, column in (("greenSpaceId", "green_space_id"), ("pestSpeciesId", "pest_species_id")):
        if key in request.args:
            conditions.append(f"m.{column}=:{column}")
            values[column] = parse_id(request.args[key])
    filters = " AND ".join(conditions)
    with app_database_engine().connect() as connection:
        rows = connection.execute(text(
            "WITH monthly AS ("
            "SELECT MONTH(DATE_ADD(m.observed_at,INTERVAL 8 HOUR)) AS month_no,m.green_space_id,m.pest_species_id,"
            "COUNT(*) AS monitoring_count,SUM(m.affected_area_m2) AS area,SUM(m.affected_plant_count) AS plants,"
            "0 AS treatments,0 AS reviewed,0 AS effective,0 AS partial_result,0 AS ineffective,0 AS late "
            "FROM pest_monitoring m JOIN green_space g USING (green_space_id) "
            f"WHERE {filters} AND m.review_status='APPROVED' AND m.observed_at>=:period_start "
            "AND m.observed_at<:period_end GROUP BY month_no,m.green_space_id,m.pest_species_id "
            "UNION ALL "
            "SELECT MONTH(DATE_ADD(t.performed_at,INTERVAL 8 HOUR)),m.green_space_id,m.pest_species_id,"
            "0,NULL,NULL,COUNT(*),COUNT(t.effect_result),"
            "SUM(CASE WHEN t.effect_result='EFFECTIVE' THEN 1 ELSE 0 END),"
            "SUM(CASE WHEN t.effect_result='PARTIAL' THEN 1 ELSE 0 END),"
            "SUM(CASE WHEN t.effect_result='INEFFECTIVE' THEN 1 ELSE 0 END),"
            "SUM(CASE WHEN t.effect_review_late=1 THEN 1 ELSE 0 END) "
            "FROM pest_treatment t JOIN pest_monitoring m USING (pest_monitoring_id) "
            "JOIN green_space g USING (green_space_id) "
            f"WHERE {filters} AND t.performed_at>=:period_start AND t.performed_at<:period_end "
            "GROUP BY MONTH(DATE_ADD(t.performed_at,INTERVAL 8 HOUR)),m.green_space_id,m.pest_species_id"
            ") SELECT month_no,green_space_id,pest_species_id,"
            "SUM(monitoring_count) AS monitorings,SUM(area) AS area,SUM(plants) AS plants,"
            "SUM(treatments) AS treatments,SUM(reviewed) AS reviewed,SUM(effective) AS effective,"
            "SUM(partial_result) AS partial_result,SUM(ineffective) AS ineffective,SUM(late) AS late "
            "FROM monthly GROUP BY month_no,green_space_id,pest_species_id "
            "ORDER BY month_no,green_space_id,pest_species_id"
        ), values)
        items = [{
            "month": row.month_no, "greenSpaceId": str(row.green_space_id), "pestSpeciesId": str(row.pest_species_id),
            "monitoringCount": int(row.monitorings), "affectedAreaM2": str(row.area) if row.area is not None else None,
            "affectedPlantCount": int(row.plants) if row.plants is not None else None,
            "treatmentCount": int(row.treatments), "effectReviewCount": int(row.reviewed),
            "effectiveCount": int(row.effective), "partialCount": int(row.partial_result),
            "ineffectiveCount": int(row.ineffective), "lateReviewCount": int(row.late),
        } for row in rows]
    return jsonify(year=year, items=items)
