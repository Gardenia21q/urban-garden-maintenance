"""Maintain one plant configuration per green space and species."""

from datetime import UTC
from decimal import Decimal

from flask import Blueprint, abort, current_app, jsonify, request
from sqlalchemy import text

from .access import RESOURCE, require_user
from .accounts import parse_id
from .audit import record_event
from .auth import require_csrf
from .database import app_database_engine
from .resource_input import choice, fixed, timestamp, unsigned

bp = Blueprint("plant_configurations", __name__, url_prefix="/api/v1")
STATES = ("SEEDLING", "MATURE", "AGING")


@bp.get("/green-spaces/<identifier>/plant-configurations")
def list_configurations(identifier: str):
    require_user(RESOURCE)
    green = parse_id(identifier)
    with app_database_engine().connect() as connection:
        if connection.execute(text(
            "SELECT 1 FROM green_space WHERE green_space_id=:green"
        ), {"green": green}).first() is None:
            abort(404)
        rows = connection.execute(text(
            "SELECT p.planting_configuration_id, p.plant_species_id, s.species_name, p.planted_quantity,"
            "p.planted_area_m2, p.planted_at, p.growth_status, p.updated_at "
            "FROM planting_configuration p JOIN plant_species s USING (plant_species_id) "
            "WHERE p.green_space_id=:green ORDER BY p.plant_species_id"
        ), {"green": green}).mappings()
        items = [
            {"plantingConfigurationId": str(row["planting_configuration_id"]),
             "plantSpeciesId": str(row["plant_species_id"]), "speciesName": row["species_name"],
             "plantedQuantity": row["planted_quantity"], "plantedAreaM2": str(row["planted_area_m2"]),
             "growthStatus": row["growth_status"], "plantedAt": row["planted_at"].replace(tzinfo=UTC).isoformat(),
             "updatedAt": row["updated_at"].replace(tzinfo=UTC).isoformat()}
            for row in rows
        ]
    return jsonify(items=items)


@bp.put("/green-spaces/<identifier>/plant-configurations/<plant_id>")
def set_configuration(identifier: str, plant_id: str):
    user = require_user(RESOURCE)
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    if data.keys() != {"plantedQuantity", "plantedAreaM2", "plantedAt", "growthStatus"}:
        abort(422)
    occurred = current_app.extensions["clock"]().astimezone(UTC)
    now = occurred.replace(tzinfo=None)
    planted = timestamp(data["plantedAt"])
    if planted.year < 1000 or planted > now:
        abort(422)
    values = {
        "green": parse_id(identifier), "plant": parse_id(plant_id),
        "quantity": unsigned(data["plantedQuantity"], 2**32 - 1),
        "area": fixed(data["plantedAreaM2"], 12, 2, minimum=Decimal(0)),
        "planted": planted, "state": choice(data["growthStatus"], STATES), "now": now,
    }
    with app_database_engine().begin() as connection:
        if connection.execute(text(
            "SELECT 1 FROM green_space WHERE green_space_id=:green FOR SHARE"
        ), values).first() is None:
            abort(404)
        if connection.execute(text(
            "SELECT 1 FROM plant_species WHERE plant_species_id=:plant FOR SHARE"
        ), values).first() is None:
            abort(422)
        connection.execute(text(
            "INSERT INTO planting_configuration (green_space_id,plant_species_id,planted_quantity,planted_area_m2,"
            "planted_at,growth_status,updated_at) VALUES (:green,:plant,:quantity,:area,:planted,:state,:now) "
            "ON DUPLICATE KEY UPDATE planted_quantity=:quantity,planted_area_m2=:area,"
            "planted_at=:planted,growth_status=:state,updated_at=:now"
        ), values)
        configuration = connection.execute(text(
            "SELECT planting_configuration_id FROM planting_configuration "
            "WHERE green_space_id=:green AND plant_species_id=:plant FOR UPDATE"
        ), values).scalar_one()
        record_event(connection, operator_id=int(user["userAccountId"]), occurred_at=occurred,
                     action="UPSERT", object_type="planting_configuration", object_id=configuration,
                     changes={"quantity": values["quantity"]})
    return jsonify(plantingConfigurationId=str(configuration))
