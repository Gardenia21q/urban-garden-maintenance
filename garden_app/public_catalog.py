"""Expose a public field allowlist for green spaces and registered adoption targets."""

from decimal import Decimal

from flask import Blueprint, abort, current_app, jsonify, render_template, request
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from .access import INSTITUTION, require_user
from .accounts import parse_id
from .audit import record_event
from .auth import require_csrf
from .database import app_database_engine
from .maintenance_plans import DISTRICT_FILTER, institution_district
from .resource_input import choice, fixed

bp = Blueprint("public_catalog", __name__)
TARGET_TYPES = ("GREEN_SPACE", "ANCIENT_TREE", "FACILITY")
TARGET_JOINS = (
    "LEFT JOIN green_space g ON g.green_space_id=a.green_space_id "
    "LEFT JOIN ancient_tree t ON t.ancient_tree_id=a.ancient_tree_id "
    "LEFT JOIN green_space tg ON tg.green_space_id=t.green_space_id "
    "LEFT JOIN irrigation_facility f ON f.irrigation_facility_id=a.irrigation_facility_id "
    "LEFT JOIN green_space fg ON fg.green_space_id=f.green_space_id"
)
TARGETS = f"FROM adoption_target a {TARGET_JOINS}"
TARGET_SCOPE = (
    f"((a.target_type='GREEN_SPACE' AND {DISTRICT_FILTER}) "
    "OR (a.target_type='ANCIENT_TREE' AND (t.green_space_id IS NULL "
    "OR CAST(tg.district_name AS BINARY)=CAST(:district AS BINARY))) "
    "OR (a.target_type='FACILITY' AND CAST(fg.district_name AS BINARY)=CAST(:district AS BINARY)))"
)
REFERENCES = {
    "GREEN_SPACE": ("g", "green_space_id", "g.name", "FROM green_space g", DISTRICT_FILTER),
    "ANCIENT_TREE": ("t", "ancient_tree_id",
                     "t.species_name", "FROM ancient_tree t LEFT JOIN green_space g USING (green_space_id)",
                     f"(t.green_space_id IS NULL OR {DISTRICT_FILTER})"),
    "FACILITY": ("f", "irrigation_facility_id",
                 "f.facility_type", "FROM irrigation_facility f JOIN green_space g USING (green_space_id)", DISTRICT_FILTER),
}
FACILITY_NAMES = {"SPRINKLER": "喷灌设施", "DRIP": "滴灌设施", "INTAKE": "取水设施", "RESERVOIR": "蓄水设施", "PUMP": "泵站设施"}


def load_target(connection: Connection, kind: str, identifier: int, *, lock: bool = False):
    """Return a registered target in this deployment's public scope."""
    return connection.execute(text(
        f"SELECT a.target_type,a.target_id {TARGETS} "
        f"WHERE {TARGET_SCOPE} AND a.target_type=:kind AND a.target_id=:id" + (" FOR UPDATE OF a" if lock else "")
    ), {"kind": kind, "id": identifier, "district": institution_district()}).first()


def public_target(row):
    if row.target_type == "FACILITY":
        display = FACILITY_NAMES[row.facility_type]
    else:
        display = row.name if row.target_type == "GREEN_SPACE" else row.species_name
    return {"targetType": row.target_type, "targetId": str(row.target_id), "displayName": display}


def _pagination():
    try:
        page = int(request.args.get("page", "1"))
        size = int(request.args.get("size", "50"))
    except ValueError:
        abort(422)
    if not 1 <= page <= 2_147_483_647 or not 1 <= size <= 100:
        abort(422)
    return page, size


@bp.get("/api/v1/public/green-spaces")
@bp.get("/public/green-spaces")
def nearby_green_spaces():
    html = not request.path.startswith("/api/")
    if html and not request.args:
        return render_template("public_nearby.html", items=None)
    longitude = fixed(request.args.get("longitude"), 9, 6, minimum=Decimal(-180), maximum=Decimal(180))
    latitude = fixed(request.args.get("latitude"), 8, 6, minimum=Decimal(-90), maximum=Decimal(90))
    radius = fixed(request.args.get("radiusKm", "3"), 4, 2, minimum=Decimal("0.01"), maximum=Decimal(10))
    page, size = _pagination()
    with app_database_engine().connect() as connection:
        rows = connection.execute(text(
            "WITH nearby AS ("
            "SELECT g.green_space_id,g.name,g.space_type,g.district_name,g.center_longitude,g.center_latitude,"
            "2*6371.0088*ASIN(SQRT(LEAST(1,POWER(SIN(RADIANS((g.center_latitude-:lat)/2)),2)"
            "+COS(RADIANS(:lat))*COS(RADIANS(g.center_latitude))"
            "*POWER(SIN(RADIANS((g.center_longitude-:lon)/2)),2)))) AS distance "
            f"FROM green_space g WHERE {DISTRICT_FILTER}"
            ") SELECT * FROM nearby WHERE distance<=:radius "
            "ORDER BY distance,green_space_id LIMIT :limit OFFSET :offset"
        ), {"lat": latitude, "lon": longitude, "radius": radius, "district": institution_district(),
            "limit": size, "offset": (page - 1) * size})
        items = [{"name": row.name, "spaceType": row.space_type, "districtName": row.district_name,
                  "centerLongitude": str(row.center_longitude), "centerLatitude": str(row.center_latitude),
                  "distanceKm": f"{row.distance:.3f}"} for row in rows]
    if html:
        return render_template("public_nearby.html", items=items)
    return jsonify(radiusKm=f"{radius:.2f}", items=items, page=page, size=size)


@bp.get("/api/v1/public/adoption-projects")
@bp.get("/public/adoption-projects")
def adoption_projects():
    page, size = _pagination()
    kind = request.args.get("targetType")
    params = {"district": institution_district(), "limit": size, "offset": (page - 1) * size}
    scope = TARGET_SCOPE
    if kind is not None:
        params["kind"] = choice(kind, TARGET_TYPES)
        scope += " AND a.target_type=:kind"
    with app_database_engine().connect() as connection:
        rows = connection.execute(text(
            f"SELECT a.target_type,a.target_id,g.name,t.species_name,f.facility_type {TARGETS} "
            f"WHERE {scope} ORDER BY a.target_type,a.target_id LIMIT :limit OFFSET :offset"
        ), params)
        items = [public_target(row) for row in rows]
    if not request.path.startswith("/api/"):
        return render_template("public_adoption_projects.html", items=items)
    return jsonify(items=items, page=page, size=size)


@bp.get("/api/v1/admin/adoption-target-options")
def list_target_options():
    require_user(INSTITUTION)
    kind = choice(request.args.get("targetType"), TARGET_TYPES)
    district = institution_district()
    alias, column, display, source, scope = REFERENCES[kind]
    with app_database_engine().connect() as connection:
        rows = connection.execute(text(
            f"SELECT {alias}.{column} AS target_id, {display} AS label {source} WHERE {scope} "
            f"AND NOT EXISTS (SELECT 1 FROM adoption_target a WHERE a.target_type=:kind AND a.target_id={alias}.{column}) "
            "ORDER BY label, target_id"
        ), {"district": district, "kind": kind})
        items = [{"targetId": str(row.target_id),
                  "displayName": FACILITY_NAMES[row.label] if kind == "FACILITY" else row.label} for row in rows]
    response = jsonify(items=items)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.post("/api/v1/admin/adoption-targets")
def register_target():
    identity = require_user(INSTITUTION)
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    if data.keys() != {"targetType", "targetId"}:
        abort(422)
    kind = choice(data["targetType"], TARGET_TYPES)
    identifier = parse_id(data["targetId"])
    alias, column, _, source, scope = REFERENCES[kind]
    try:
        with app_database_engine().begin() as connection:
            if connection.execute(text(f"SELECT 1 {source} WHERE {alias}.{column}=:id AND {scope}"),
                                  {"id": identifier, "district": institution_district()}).first() is None:
                abort(422)
            connection.execute(text(
                f"INSERT INTO adoption_target(target_type,target_id,{column}) VALUES (:kind,:id,:id)"
            ), {"kind": kind, "id": identifier})
            record_event(connection, operator_id=int(identity["userAccountId"]), occurred_at=current_app.extensions["clock"](),
                         action="REGISTER_TARGET", object_type="adoption_target", object_id=identifier,
                         changes={"target_type": kind})
    except IntegrityError as error:
        if error.orig.args[0] != 1062:
            raise
        abort(409)
    return jsonify(targetType=kind, targetId=str(identifier)), 201
