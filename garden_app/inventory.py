"""Shared transaction for changes to material and pesticide balances."""

from datetime import UTC, datetime
from decimal import Decimal

from flask import Blueprint, abort, current_app, jsonify, request
from sqlalchemy import text
from sqlalchemy.engine import Connection

from .access import CREW, INSTITUTION, PEST, require_user
from .accounts import parse_id
from .audit import record_event
from .auth import require_csrf
from .database import app_database_engine
from .resource_input import fixed, required_text

bp = Blueprint("inventory", __name__, url_prefix="/api/v1/inventory")
ITEMS = {"material": CREW, "pesticide": PEST}
MIN_QUANTITY = Decimal("0.0001")
MAX_STOCK = Decimal("99999999.9999")


def change_stock(
    connection: Connection, *, item_type: str, item_id: int, delta: Decimal,
    reason: str, actor_id: int, occurred: datetime, reverses: int | None = None,
) -> tuple[int, Decimal]:
    """Use the caller's transaction so inventory can follow its business record."""
    if not connection.in_transaction():
        raise ValueError("Inventory writes require an active business transaction.")
    if (item_type not in ITEMS or not delta.is_finite() or not MIN_QUANTITY <= abs(delta) <= MAX_STOCK
            or delta != delta.quantize(MIN_QUANTITY)):
        abort(422)
    item_column = f"{item_type}_id"
    current = connection.execute(text(
        f"SELECT stock_quantity FROM {item_type} WHERE {item_column}=:id FOR UPDATE"
    ), {"id": item_id}).scalar_one_or_none()
    if current is None:
        abort(404)
    after = current + delta
    if not 0 <= after <= MAX_STOCK:
        abort(409)
    movement_type = "REVERSAL" if reverses is not None else ("REPLENISHMENT" if delta > 0 else "CONSUMPTION")
    connection.execute(text(
        f"UPDATE {item_type} SET stock_quantity=:balance WHERE {item_column}=:id"
    ), {"balance": after, "id": item_id})
    movement = connection.execute(text(
        f"INSERT INTO inventory_movement({item_column},movement_type,quantity_delta,stock_after,"
        "reason,operator_id,occurred_at,reverses_movement_id) VALUES (:id,:type,:delta,:balance,:reason,:actor,:now,:reverses)"
    ), {"id": item_id, "type": movement_type, "delta": delta, "balance": after, "reason": reason,
        "actor": actor_id, "now": occurred.astimezone(UTC).replace(tzinfo=None), "reverses": reverses}).lastrowid
    record_event(connection, operator_id=actor_id, occurred_at=occurred, action=movement_type,
                 object_type="inventory", object_id=movement, changes={"quantity": delta, "stock_quantity": after})
    return movement, after


def _item_type(value) -> str:
    if not isinstance(value, str) or value not in ITEMS:
        abort(422)
    return value


def _pagination() -> tuple[int, int]:
    try:
        page = int(request.args.get("page", "1"))
        size = int(request.args.get("size", "50"))
    except ValueError:
        abort(422)
    if not 1 <= page <= 2_147_483_647 or not 1 <= size <= 100:
        abort(422)
    return page, size


@bp.get("/balances")
def balances():
    identity = require_user(INSTITUTION, *ITEMS.values())
    kind = _item_type(request.args.get("itemType"))
    if {INSTITUTION, ITEMS[kind]}.isdisjoint(identity["roles"]):
        abort(403)
    page, size = _pagination()
    with app_database_engine().connect() as connection:
        rows = connection.execute(text(
            f"SELECT {kind}_id AS item_id,{kind}_name AS item_name,stock_unit,stock_quantity "
            f"FROM {kind} ORDER BY {kind}_id LIMIT :limit OFFSET :offset"
        ), {"limit": size, "offset": (page - 1) * size})
        items = [{"itemId": str(row.item_id), "itemName": row.item_name, "stockUnit": row.stock_unit,
                  "stockQuantity": str(row.stock_quantity)} for row in rows]
    return jsonify(items=items, page=page, size=size)


@bp.get("/movements")
def movements():
    require_user(INSTITUTION)
    page, size = _pagination()
    filters = ""
    parameters = {"limit": size, "offset": (page - 1) * size}
    kind = request.args.get("itemType")
    identifier = request.args.get("itemId")
    if kind is not None:
        column = f"{_item_type(kind)}_id"
        if identifier is None:
            filters = f"WHERE {column} IS NOT NULL"
        else:
            filters = f"WHERE {column}=:item"
            parameters["item"] = parse_id(identifier)
    elif identifier is not None:
        abort(422)
    with app_database_engine().connect() as connection:
        rows = connection.execute(text(
            "SELECT inventory_movement_id,material_id,pesticide_id,movement_type,quantity_delta,"
            f"stock_after,reason,operator_id,occurred_at,reverses_movement_id FROM inventory_movement {filters} "
            "ORDER BY inventory_movement_id DESC LIMIT :limit OFFSET :offset"
        ), parameters)
        items = [
            {"movementId": str(row.inventory_movement_id),
             "itemType": "material" if row.material_id is not None else "pesticide",
             "itemId": str(row.material_id if row.material_id is not None else row.pesticide_id),
             "movementType": row.movement_type, "quantityDelta": str(row.quantity_delta),
             "stockAfter": str(row.stock_after), "reason": row.reason,
             "operatorId": str(row.operator_id) if row.operator_id is not None else None,
             "reversesMovementId": str(row.reverses_movement_id) if row.reverses_movement_id is not None else None,
             "occurredAt": row.occurred_at.replace(tzinfo=UTC).isoformat()} for row in rows
        ]
    return jsonify(items=items, page=page, size=size)


@bp.post("/replenishments")
def replenish():
    identity = require_user(INSTITUTION)
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    if data.keys() != {"itemType", "itemId", "quantity", "reason"}:
        abort(422)
    kind = _item_type(data["itemType"])
    item = parse_id(data["itemId"])
    quantity = fixed(data["quantity"], 12, 4, minimum=MIN_QUANTITY)
    reason = required_text(data["reason"], 500)
    with app_database_engine().begin() as connection:
        movement, after = change_stock(connection, item_type=kind, item_id=item, delta=quantity,
                                       reason=reason, actor_id=int(identity["userAccountId"]),
                                       occurred=current_app.extensions["clock"]())
    return jsonify(movementId=str(movement), stockQuantity=f"{after:.4f}"), 201


@bp.post("/movements/<identifier>/reversal")
def reverse_consumption(identifier):
    actor = require_user(INSTITUTION)
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    if data.keys() != {"reason"}:
        abort(422)
    reason = required_text(data["reason"], 500)
    original = parse_id(identifier)
    with app_database_engine().begin() as connection:
        row = connection.execute(text(
            "SELECT material_id,pesticide_id,quantity_delta,movement_type FROM inventory_movement "
            "WHERE inventory_movement_id=:id FOR UPDATE"
        ), {"id": original}).first()
        if row is None:
            abort(404)
        if row.movement_type != "CONSUMPTION":
            abort(409)
        if connection.execute(text(
            "SELECT 1 FROM inventory_movement WHERE reverses_movement_id=:id"
        ), {"id": original}).first() is not None:
            abort(409)
        kind, item = ("material", row.material_id) if row.material_id is not None else ("pesticide", row.pesticide_id)
        movement, after = change_stock(
            connection, item_type=kind, item_id=item, delta=-row.quantity_delta, reason=reason,
            actor_id=int(actor["userAccountId"]), occurred=current_app.extensions["clock"](), reverses=original,
        )
    return jsonify(movementId=str(movement), reversesMovementId=identifier, stockQuantity=f"{after:.4f}"), 201
