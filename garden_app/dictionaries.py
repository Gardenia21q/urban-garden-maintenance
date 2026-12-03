"""Maintain approved shared dictionaries without rewriting historical units."""

from dataclasses import dataclass

from flask import Blueprint, abort, current_app, jsonify, request
from sqlalchemy import text

from .access import ADMIN, CREW, FACILITY, INSTITUTION, PEST, RESOURCE, require_user
from .accounts import parse_id
from .audit import record_event
from .auth import require_csrf
from .database import app_database_engine

bp = Blueprint("dictionaries", __name__, url_prefix="/api/v1")


@dataclass(frozen=True)
class Field:
    api: str
    column: str
    length: int
    nullable: bool = False
    create_only: bool = False
    choices: tuple[str, ...] = ()


@dataclass(frozen=True)
class Dictionary:
    table: str
    fields: tuple[Field, ...]
    readers: tuple[str, ...]


STOCK_UNIT = Field("stockUnit", "stock_unit", 16, create_only=True)
DICTIONARIES = {
    "maintenance-units": Dictionary("maintenance_unit", (Field("unitName", "unit_name", 120),),
                                    (RESOURCE, INSTITUTION, PEST, FACILITY)),
    "maintenance-teams": Dictionary("maintenance_team", (Field("teamName", "team_name", 120),), (INSTITUTION,)),
    "plant-species": Dictionary("plant_species", (Field("speciesName", "species_name", 120),), (RESOURCE, PEST)),
    "pest-species": Dictionary("pest_species", (
        Field("chineseName", "chinese_name", 120),
        Field("latinName", "latin_name", 120, nullable=True),
        Field("occurrencePattern", "occurrence_pattern", 16000),
        Field("dangerGrade", "danger_grade", 24, choices=("LIGHT", "MEDIUM", "HEAVY")),
    ), (PEST,)),
    "materials": Dictionary("material", (Field("materialName", "material_name", 120), STOCK_UNIT), (CREW,)),
    "pesticides": Dictionary("pesticide", (Field("pesticideName", "pesticide_name", 120), STOCK_UNIT), (PEST,)),
}


def _dictionary(kind: str) -> Dictionary:
    dictionary = DICTIONARIES.get(kind)
    if dictionary is None:
        abort(404)
    return dictionary


def _input(dictionary: Dictionary, *, create: bool) -> dict:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    fields = {field.api: field for field in dictionary.fields if create or not field.create_only}
    if not data or data.keys() - fields.keys():
        abort(422)
    if create and any(key not in data and not field.nullable for key, field in fields.items()):
        abort(422)
    values = {}
    for key, value in data.items():
        field = fields[key]
        if value is None and field.nullable:
            values[field.column] = None
            continue
        if not isinstance(value, str):
            abort(422)
        value = value.strip()
        if not value or len(value) > field.length or (field.choices and value not in field.choices):
            abort(422)
        values[field.column] = value
    return values


@bp.get("/dictionaries/roles")
def read_roles():
    require_user(ADMIN)
    with app_database_engine().connect() as connection:
        rows = connection.execute(text("SELECT role_id, role_name FROM role ORDER BY role_id"))
        return jsonify(items=[{"id": str(row.role_id), "roleName": row.role_name} for row in rows])


@bp.get("/dictionaries/<kind>")
def read_dictionary(kind: str):
    user = require_user()
    dictionary = _dictionary(kind)
    roles = {ADMIN, *dictionary.readers}
    if roles.isdisjoint(user["roles"]):
        abort(403)
    try:
        page = int(request.args.get("page", "1"))
        size = int(request.args.get("size", "50"))
    except ValueError:
        abort(422)
    if not 1 <= page <= 2_147_483_647 or not 1 <= size <= 100:
        abort(422)
    table = dictionary.table
    id_column = f"{table}_id"
    columns = ", ".join(field.column for field in dictionary.fields)
    with app_database_engine().connect() as connection:
        records = connection.execute(text(
            f"SELECT {id_column}, {columns} FROM {table} ORDER BY {id_column} LIMIT :limit OFFSET :offset"
        ), {"limit": size, "offset": (page - 1) * size}).mappings()
        items = [
            {"id": str(row[id_column]), **{field.api: row[field.column] for field in dictionary.fields}}
            for row in records
        ]
    return jsonify(items=items, page=page, size=size)


@bp.post("/admin/dictionaries/<kind>")
@bp.patch("/admin/dictionaries/<kind>/<identifier>")
def write_dictionary(kind: str, identifier: str | None = None):
    admin = require_user(ADMIN)
    require_csrf(request.headers.get("X-CSRF-Token"))
    dictionary = _dictionary(kind)
    create = identifier is None
    values = _input(dictionary, create=create)
    table = dictionary.table
    id_column = f"{table}_id"
    with app_database_engine().begin() as connection:
        if create:
            columns = ", ".join(values)
            placeholders = ", ".join(f":{key}" for key in values)
            entry_id = connection.execute(
                text(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})"), values,
            ).lastrowid
        else:
            entry_id = parse_id(identifier)
            if connection.execute(text(
                f"SELECT 1 FROM {table} WHERE {id_column}=:id FOR UPDATE"
            ), {"id": entry_id}).first() is None:
                abort(404)
            assignments = ", ".join(f"{key}=:{key}" for key in values)
            connection.execute(text(f"UPDATE {table} SET {assignments} WHERE {id_column}=:id"),
                               values | {"id": entry_id})
        record_event(
            connection, operator_id=int(admin["userAccountId"]), occurred_at=current_app.extensions["clock"](),
            action="CREATE" if create else "UPDATE", object_type=table, object_id=entry_id, changes={},
        )
    return jsonify(id=str(entry_id)), 201 if create else 200
