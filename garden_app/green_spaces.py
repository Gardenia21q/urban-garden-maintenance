"""Green-space records and role-scoped reading."""

from decimal import Decimal
import json

from flask import Blueprint, abort, current_app, jsonify, redirect, render_template, request, url_for
from sqlalchemy import text

from .access import INSTITUTION, RESOURCE, require_user
from .accounts import parse_id
from .audit import record_event
from .auth import CSRF_COOKIE, cookie_token, require_csrf
from .database import app_database_engine
from .resource_input import choice, fixed, required_text, unsigned

bp = Blueprint("green_spaces", __name__)
SPACE_TYPES = ("PARK", "PROTECTIVE", "ATTACHED", "PRODUCTION")
GRADES = ("SPECIAL", "FIRST", "SECOND")
COLUMNS = (
    "g.green_space_id, g.name, g.space_type, g.area_m2, g.district_name, g.maintenance_grade, "
    "g.center_longitude, g.center_latitude, g.established_year, g.boundary_data, "
    "g.maintenance_unit_id, u.unit_name"
)
FROM_CLAUSE = "FROM green_space AS g JOIN maintenance_unit AS u USING (maintenance_unit_id)"


def boundary_json(value) -> str | None:
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {"type", "coordinates"}:
        abort(422)
    kind = choice(value["type"], ("Polygon", "MultiPolygon"))
    polygons = [value["coordinates"]] if kind == "Polygon" else value["coordinates"]
    if not isinstance(polygons, list) or not polygons:
        abort(422)
    points = 0
    for polygon in polygons:
        if not isinstance(polygon, list) or not polygon:
            abort(422)
        for ring in polygon:
            if not isinstance(ring, list) or len(ring) < 4 or ring[0] != ring[-1]:
                abort(422)
            points += len(ring)
            if points > 10000:
                abort(422)
            for point in ring:
                if (
                    not isinstance(point, list) or len(point) != 2
                    or type(point[0]) not in (int, float) or type(point[1]) not in (int, float)
                    or not -180 <= point[0] <= 180 or not -90 <= point[1] <= 90
                ):
                    abort(422)
            locations = [(Decimal(str(lon)), Decimal(str(lat))) for lon, lat in ring]
            if sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(locations, locations[1:])) == 0:
                abort(422)
    return json.dumps(value, allow_nan=False, separators=(",", ":"))


def _output(row) -> dict:
    return {
        "greenSpaceId": str(row["green_space_id"]), "name": row["name"],
        "spaceType": row["space_type"], "areaM2": str(row["area_m2"]),
        "districtName": row["district_name"], "maintenanceGrade": row["maintenance_grade"],
        "centerLongitude": str(row["center_longitude"]), "centerLatitude": str(row["center_latitude"]),
        "establishedYear": row["established_year"],
        "boundary": json.loads(row["boundary_data"]) if row["boundary_data"] is not None else None,
        "maintenanceUnitId": str(row["maintenance_unit_id"]), "maintenanceUnitName": row["unit_name"],
    }


def _scope(identity: dict) -> tuple[list[str], dict]:
    if RESOURCE in identity["roles"]:
        return [], {}
    district = current_app.config["GARDEN_DISTRICT_NAME"]
    if not district:
        abort(503)
    return ["CAST(g.district_name AS BINARY)=CAST(:scope_district AS BINARY)"], {"scope_district": district}


def _where(conditions: list[str]) -> str:
    return "WHERE " + " AND ".join(conditions) if conditions else ""


@bp.get("/api/v1/green-spaces")
@bp.get("/green-spaces")
def list_spaces():
    identity = require_user(RESOURCE, INSTITUTION)
    conditions, values = _scope(identity)
    for key, column, choices in (
        ("districtName", "district_name", None),
        ("spaceType", "space_type", SPACE_TYPES),
        ("maintenanceGrade", "maintenance_grade", GRADES),
    ):
        value = request.args.get(key)
        if value is not None:
            conditions.append(f"g.{column}=:{column}")
            values[column] = choice(value, choices) if choices else required_text(value, 64)
    try:
        page = int(request.args.get("page", "1"))
        size = int(request.args.get("size", "50"))
    except ValueError:
        abort(422)
    if not 1 <= page <= 2_147_483_647 or not 1 <= size <= 100:
        abort(422)
    with app_database_engine().connect() as connection:
        rows = connection.execute(text(
            f"SELECT {COLUMNS} {FROM_CLAUSE} {_where(conditions)} "
            "ORDER BY g.green_space_id LIMIT :limit OFFSET :offset"
        ), values | {"limit": size + 1, "offset": (page - 1) * size}).mappings().all()
    items = [_output(row) for row in rows[:size]]
    if request.path.startswith("/api/"):
        return jsonify(items=items, page=page, size=size)
    params = {key: request.args[key] for key in ("districtName", "spaceType", "maintenanceGrade", "size")
              if key in request.args}
    return render_template(
        "green_spaces.html", items=items, can_create=RESOURCE in identity["roles"],
        previous=url_for("green_spaces.list_spaces", **(params | {"page": page - 1})) if page > 1 else None,
        following=url_for("green_spaces.list_spaces", **(params | {"page": page + 1})) if len(rows) > size else None,
    )


@bp.get("/api/v1/green-spaces/<identifier>")
@bp.get("/green-spaces/<identifier>")
def get_space(identifier: str):
    conditions, values = _scope(require_user(RESOURCE, INSTITUTION))
    conditions.append("g.green_space_id=:id")
    with app_database_engine().connect() as connection:
        row = connection.execute(text(
            f"SELECT {COLUMNS} {FROM_CLAUSE} {_where(conditions)}"
        ), values | {"id": parse_id(identifier)}).mappings().first()
    if row is None:
        abort(404)
    item = _output(row)
    if request.path.startswith("/api/"):
        return jsonify(item)
    return render_template("green_space.html", item=item)


@bp.get("/green-spaces/new")
def new_space():
    require_user(RESOURCE)
    with app_database_engine().connect() as connection:
        units = connection.execute(text(
            "SELECT maintenance_unit_id, unit_name FROM maintenance_unit ORDER BY unit_name, maintenance_unit_id"
        )).mappings().all()
    return render_template("green_space_form.html", units=units, csrf=cookie_token(CSRF_COOKIE),
                           district=current_app.config["GARDEN_DISTRICT_NAME"])


@bp.post("/api/v1/green-spaces")
@bp.post("/green-spaces")
def create_space():
    user = require_user(RESOURCE)
    is_api = request.path.startswith("/api/")
    if is_api:
        require_csrf(request.headers.get("X-CSRF-Token"))
        data = request.get_json(silent=True)
    else:
        data = request.form.to_dict()
        require_csrf(data.pop("csrf_token", None))
        try:
            data["establishedYear"] = int(data.get("establishedYear", ""))
            data["boundary"] = json.loads(data["boundary"]) if data.get("boundary") else None
        except ValueError:
            abort(422)
    if not isinstance(data, dict):
        abort(400)
    if data.keys() - {
        "name", "spaceType", "areaM2", "districtName", "maintenanceGrade", "centerLongitude",
        "centerLatitude", "establishedYear", "boundary", "maintenanceUnitId",
    }:
        abort(422)
    district = required_text(data.get("districtName"), 64)
    configured = current_app.config["GARDEN_DISTRICT_NAME"]
    if configured and district != configured:
        abort(422)
    values = {
        "name": required_text(data.get("name"), 120),
        "type": choice(data.get("spaceType"), SPACE_TYPES),
        "area": fixed(data.get("areaM2"), 12, 2, minimum=Decimal("0.01")),
        "district": district,
        "grade": choice(data.get("maintenanceGrade"), GRADES),
        "lon": fixed(data.get("centerLongitude"), 9, 6, minimum=Decimal(-180), maximum=Decimal(180)),
        "lat": fixed(data.get("centerLatitude"), 8, 6, minimum=Decimal(-90), maximum=Decimal(90)),
        "year": unsigned(data.get("establishedYear"), 65535),
        "boundary": boundary_json(data.get("boundary")),
        "unit": parse_id(data.get("maintenanceUnitId")),
    }
    with app_database_engine().begin() as connection:
        if connection.execute(text(
            "SELECT 1 FROM maintenance_unit WHERE maintenance_unit_id=:unit FOR SHARE"
        ), {"unit": values["unit"]}).first() is None:
            abort(422)
        identifier = connection.execute(text(
            "INSERT INTO green_space(name,space_type,area_m2,district_name,maintenance_grade,center_longitude,"
            "center_latitude,established_year,boundary_data,maintenance_unit_id) "
            "VALUES (:name,:type,:area,:district,:grade,:lon,:lat,:year,:boundary,:unit)"
        ), values).lastrowid
        record_event(connection, operator_id=int(user["userAccountId"]), occurred_at=current_app.extensions["clock"](),
                     action="CREATE", object_type="green_space", object_id=identifier, changes={})
    if is_api:
        return jsonify(greenSpaceId=str(identifier)), 201
    return redirect(url_for("green_spaces.get_space", identifier=identifier), code=303)
