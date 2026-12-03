"""Ancient-tree registration, with an optional green-space association."""

from datetime import date

from flask import Blueprint, abort, current_app, jsonify, request
from sqlalchemy import text

from .access import RESOURCE, require_user
from .accounts import parse_id
from .audit import record_event
from .auth import require_csrf
from .database import app_database_engine
from .resource_input import choice, required_text, unsigned

bp = Blueprint("ancient_trees", __name__, url_prefix="/api/v1/ancient-trees")
PROTECTION = ("FIRST", "SECOND", "THIRD", "FAMOUS")
GROWTH = ("GOOD", "FAIR", "WEAK", "ENDANGERED")


def _recognized_date(value):
    if not isinstance(value, str):
        abort(422)
    try:
        recognized = date.fromisoformat(value)
    except ValueError:
        abort(422)
    if recognized.isoformat() != value or recognized.year < 1000:
        abort(422)
    return recognized


FIELDS = {
    "speciesName": ("species_name", lambda value: required_text(value, 120)),
    "treeAgeYears": ("tree_age_years", lambda value: unsigned(value, 65535)),
    "protectionGrade": ("protection_grade", lambda value: choice(value, PROTECTION)),
    "growthStatus": ("growth_status", lambda value: choice(value, GROWTH)),
    "greenSpaceId": ("green_space_id", lambda value: None if value is None else parse_id(value)),
    "locationDescription": ("location_description", lambda value: required_text(value, 500)),
    "ownershipUnitName": ("ownership_unit_name", lambda value: required_text(value, 120)),
    "recognizedDate": ("recognized_date", _recognized_date),
}
COLUMNS = ", ".join(column for column, _ in FIELDS.values())
APPROVED_COUNT = (
    "(SELECT COUNT(*) FROM tree_rejuvenation AS r "
    "WHERE r.ancient_tree_id=ancient_tree.ancient_tree_id AND r.review_status='APPROVED') AS rejuvenation_count"
)


def _output(row) -> dict:
    data = {key: row[column] for key, (column, _) in FIELDS.items()}
    data["ancientTreeId"] = str(row["ancient_tree_id"])
    data["rejuvenationCount"] = row["rejuvenation_count"]
    data["recognizedDate"] = data["recognizedDate"].isoformat()
    if data["greenSpaceId"] is not None:
        data["greenSpaceId"] = str(data["greenSpaceId"])
    return data


@bp.get("")
def list_trees():
    require_user(RESOURCE)
    try:
        page = int(request.args.get("page", "1"))
        size = int(request.args.get("size", "50"))
    except ValueError:
        abort(422)
    if not 1 <= page <= 2_147_483_647 or not 1 <= size <= 100:
        abort(422)
    green = request.args.get("greenSpaceId")
    filters = "WHERE green_space_id=:green" if green is not None else ""
    params = {"limit": size, "offset": (page - 1) * size}
    if green is not None:
        params["green"] = parse_id(green)
    with app_database_engine().connect() as connection:
        rows = connection.execute(text(
            f"SELECT ancient_tree_id, {COLUMNS}, {APPROVED_COUNT} FROM ancient_tree {filters} "
            "ORDER BY ancient_tree_id LIMIT :limit OFFSET :offset"
        ), params).mappings()
        return jsonify(items=[_output(row) for row in rows], page=page, size=size)


@bp.get("/<identifier>")
def get_tree(identifier: str):
    require_user(RESOURCE)
    with app_database_engine().connect() as connection:
        row = connection.execute(text(
            f"SELECT ancient_tree_id, {COLUMNS}, {APPROVED_COUNT} FROM ancient_tree WHERE ancient_tree_id=:id"
        ), {"id": parse_id(identifier)}).mappings().first()
    if row is None:
        abort(404)
    return jsonify(_output(row))


@bp.post("")
@bp.patch("/<identifier>")
def save_tree(identifier: str | None = None):
    actor = require_user(RESOURCE)
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    create = identifier is None
    if not data or data.keys() - FIELDS.keys() or (create and FIELDS.keys() - {"greenSpaceId"} - data.keys()):
        abort(422)
    values = {FIELDS[key][0]: FIELDS[key][1](value) for key, value in data.items()}
    with app_database_engine().begin() as connection:
        if values.get("green_space_id") is not None and connection.execute(text(
            "SELECT 1 FROM green_space WHERE green_space_id=:green_space_id FOR SHARE"
        ), values).first() is None:
            abort(422)
        changes = {}
        if create:
            columns = ", ".join(values)
            placeholders = ", ".join(f":{column}" for column in values)
            tree = connection.execute(
                text(f"INSERT INTO ancient_tree ({columns}) VALUES ({placeholders})"), values,
            ).lastrowid
        else:
            tree = parse_id(identifier)
            prior = connection.execute(text(
                "SELECT growth_status FROM ancient_tree WHERE ancient_tree_id=:id FOR UPDATE"
            ), {"id": tree}).first()
            if prior is None:
                abort(404)
            if "growth_status" in values:
                changes = {"prior_growth_status": prior.growth_status, "growth_status": values["growth_status"]}
            assignments = ", ".join(f"{column}=:{column}" for column in values)
            connection.execute(
                text(f"UPDATE ancient_tree SET {assignments} WHERE ancient_tree_id=:id"), values | {"id": tree},
            )
        record_event(connection, operator_id=int(actor["userAccountId"]), occurred_at=current_app.extensions["clock"](),
                     action="CREATE" if create else "UPDATE", object_type="ancient_tree", object_id=tree, changes=changes)
    return jsonify(ancientTreeId=str(tree)), 201 if create else 200
