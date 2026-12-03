"""Record completed field activities, material usage, and controlled photos."""

from decimal import Decimal

from flask import Blueprint, abort, jsonify, request
from sqlalchemy import text
from sqlalchemy.engine import Connection

from .access import CREW, INSTITUTION, require_user
from .accounts import parse_id
from .attachments import claim_attachment
from .audit import record_event
from .auth import require_csrf
from .database import app_database_engine
from .inventory import change_stock
from .resource_input import fixed, required_text, timestamp
from .work_orders import ORDER_SOURCE, _timestamp, lock_order, order_clock, order_scope

bp = Blueprint("work_logs", __name__, url_prefix="/api/v1/work-orders")


def _bind_photo(connection: Connection, identifier: str, work_log: int, actor: dict) -> None:
    if not isinstance(identifier, str):
        abort(422)
    if connection.execute(text("SELECT 1 FROM attachment WHERE work_log_id=:id LIMIT 1"),
                          {"id": work_log}).first() is not None:
        abort(409)
    claim_attachment(connection, identifier=identifier, context="work_log", record_id=work_log, user=actor)
    connection.execute(text(
        "UPDATE work_log SET photo_path=:photo WHERE work_log_id=:id AND photo_path IS NULL"
    ), {"photo": identifier, "id": work_log})


@bp.get("/<identifier>/work-logs")
def list_logs(identifier: str):
    actor = require_user(CREW, INSTITUTION)
    order = parse_id(identifier)
    scope, params = order_scope(actor)
    with app_database_engine().connect() as connection:
        if connection.execute(text(
            f"SELECT 1 {ORDER_SOURCE} WHERE w.work_order_id=:id AND {scope}"
        ), params | {"id": order}).first() is None:
            abort(404)
        rows = connection.execute(text(
            "SELECT l.work_log_id,l.started_at,l.ended_at,l.work_description,l.labor_hours,l.weather_condition,"
            "a.attachment_id FROM work_log l LEFT JOIN attachment a ON a.work_log_id=l.work_log_id "
            "AND a.work_order_id=l.work_order_id AND a.context_kind='work_log' "
            "WHERE l.work_order_id=:id ORDER BY l.work_log_id"
        ), {"id": order}).all()
        usage_by_log = {}
        for usage in connection.execute(text(
            "SELECT m.material_usage_id,m.work_log_id,m.material_id,m.issued_quantity,m.unit_price "
            "FROM material_usage m JOIN work_log l USING (work_log_id) "
            "WHERE l.work_order_id=:id ORDER BY m.material_usage_id"
        ), {"id": order}):
            usage_by_log.setdefault(usage.work_log_id, []).append(
                {"materialUsageId": str(usage.material_usage_id), "materialId": str(usage.material_id),
                 "quantity": str(usage.issued_quantity), "unitPrice": str(usage.unit_price)}
            )
    return jsonify(items=[
        {"workLogId": str(row.work_log_id), "startedAt": _timestamp(row.started_at), "endedAt": _timestamp(row.ended_at),
         "workDescription": row.work_description, "laborHours": str(row.labor_hours), "weatherCondition": row.weather_condition,
         "attachmentId": row.attachment_id, "materials": usage_by_log.get(row.work_log_id, [])}
        for row in rows
    ])


@bp.post("/<identifier>/work-logs")
def create_log(identifier: str):
    actor = require_user(CREW)
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    required = {"startedAt", "endedAt", "workDescription", "laborHours", "materials"}
    if not required <= data.keys() or data.keys() - (required | {"attachmentId", "weatherCondition"}):
        abort(422)
    order = parse_id(identifier)
    actor_id = int(actor["userAccountId"])
    occurred = order_clock()
    start, end = timestamp(data["startedAt"]), timestamp(data["endedAt"])
    if start.year < 1000 or not start <= end <= occurred.replace(tzinfo=None):
        abort(422)
    weather = data.get("weatherCondition")
    if weather is not None:
        weather = required_text(weather, 80)
    values = {"id": order, "actor": actor_id, "start": start, "end": end, "weather": weather,
              "description": required_text(data["workDescription"], 16000),
              "hours": fixed(data["laborHours"], 10, 2, minimum=Decimal(0))}
    if not isinstance(data["materials"], list) or len(data["materials"]) > 100:
        abort(422)
    materials = []
    for item in data["materials"]:
        if not isinstance(item, dict) or item.keys() != {"materialId", "quantity", "unitPrice"}:
            abort(422)
        materials.append((
            parse_id(item["materialId"]), fixed(item["quantity"], 12, 4, minimum=Decimal("0.0001")),
            fixed(item["unitPrice"], 12, 4, minimum=Decimal(0)),
        ))
    with app_database_engine().begin() as connection:
        row = lock_order(connection, order, actor, crew_only=True)
        if row.order_status != "IN_PROGRESS" or (row.assignment_accepted_at and start < row.assignment_accepted_at):
            abort(409)
        log_id = connection.execute(text(
            "INSERT INTO work_log(work_order_id,worker_user_account_id,started_at,ended_at,work_description,"
            "labor_hours,weather_condition) VALUES (:id,:actor,:start,:end,:description,:hours,:weather)"
        ), values).lastrowid
        for material, quantity, price in sorted(materials, key=lambda entry: entry[0]):
            movement, _ = change_stock(connection, item_type="material", item_id=material, delta=-quantity,
                                       reason="工单作业领用", actor_id=actor_id, occurred=occurred)
            usage = connection.execute(text(
                "INSERT INTO material_usage(work_log_id,material_id,issued_quantity,unit_price) "
                "VALUES (:log,:item,:quantity,:price)"
            ), {"log": log_id, "item": material, "quantity": quantity, "price": price}).lastrowid
            connection.execute(text(
                "UPDATE inventory_movement SET material_usage_id=:usage WHERE inventory_movement_id=:movement"
            ), {"usage": usage, "movement": movement})
        if data.get("attachmentId") is not None:
            _bind_photo(connection, data["attachmentId"], log_id, actor)
        record_event(connection, operator_id=actor_id, occurred_at=occurred, action="CREATE",
                     object_type="work_log", object_id=log_id, changes={})
    return jsonify(workLogId=str(log_id)), 201


@bp.post("/<identifier>/work-logs/<log_id>/photo")
def add_photo(identifier: str, log_id: str):
    actor = require_user(CREW)
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    if data.keys() != {"attachmentId"}:
        abort(422)
    order, log = parse_id(identifier), parse_id(log_id)
    with app_database_engine().begin() as connection:
        row = lock_order(connection, order, actor, crew_only=True)
        if (row.order_status not in ("IN_PROGRESS", "COMPLETED") or row.acceptance_result is not None
                or row.inspection_submitted_at is not None):
            abort(409)
        if connection.execute(text(
            "SELECT 1 FROM work_log WHERE work_log_id=:log AND work_order_id=:order"
        ), {"log": log, "order": order}).first() is None:
            abort(404)
        _bind_photo(connection, data["attachmentId"], log, actor)
        record_event(connection, operator_id=int(actor["userAccountId"]), occurred_at=order_clock(),
                     action="BIND_PHOTO", object_type="work_log", object_id=log, changes={})
    return jsonify(workLogId=log_id, attachmentId=data["attachmentId"])
