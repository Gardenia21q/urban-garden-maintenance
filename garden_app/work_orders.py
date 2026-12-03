"""Create, dispatch, and accept work orders with district and crew scope."""

from datetime import UTC, datetime

from flask import Blueprint, abort, current_app, g, jsonify, request
from sqlalchemy import text
from sqlalchemy.engine import Connection

from .access import CREW, INSTITUTION, require_user
from .accounts import parse_id
from .audit import record_event
from .auth import require_csrf
from .database import app_database_engine
from .maintenance_plans import DISTRICT_FILTER, WORK_TYPES, institution_district, require_plan_for_order
from .resource_input import choice, timestamp

bp = Blueprint("work_orders", __name__, url_prefix="/api/v1/work-orders")
STATES = ("PENDING_DISPATCH", "DISPATCHED", "IN_PROGRESS", "COMPLETED", "ACCEPTED", "VOID")
ORDER_SOURCE = "FROM work_order w JOIN green_space g USING (green_space_id)"


def order_clock() -> datetime:
    when = current_app.extensions["clock"]().astimezone(UTC)
    return when.replace(microsecond=when.microsecond // 1000 * 1000)


def order_scope(identity: dict, *, crew_only: bool = False) -> tuple[str, dict]:
    if not crew_only and INSTITUTION in identity["roles"]:
        return DISTRICT_FILTER, {"district": institution_district()}
    team = identity["maintenanceTeamId"]
    if team is None:
        abort(403)
    return "w.maintenance_team_id=:team", {"team": int(team)}


def lock_order(connection: Connection, identifier: int, identity: dict, *, crew_only: bool = False):
    condition, params = order_scope(identity, crew_only=crew_only)
    row = connection.execute(text(
        f"SELECT w.* {ORDER_SOURCE} WHERE w.work_order_id=:id AND {condition} FOR UPDATE OF w"
    ), params | {"id": identifier}).first()
    if row is None:
        abort(404)
    return row


def _timestamp(value) -> str | None:
    return value.replace(tzinfo=UTC).isoformat(timespec="milliseconds") if value is not None else None


def _order_summary(row) -> dict:
    return {"workOrderId": str(row.work_order_id), "greenSpaceId": str(row.green_space_id),
            "parentWorkOrderId": str(row.parent_work_order_id) if row.parent_work_order_id else None,
            "maintenanceTeamId": str(row.maintenance_team_id), "workType": row.work_type,
            "orderStatus": row.order_status, "dueAt": _timestamp(row.due_at),
            "dispatchedAt": _timestamp(row.dispatched_at), "assignmentAcceptedAt": _timestamp(row.assignment_accepted_at),
            "completedAt": _timestamp(row.completed_at), "inspectionSubmittedAt": _timestamp(row.inspection_submitted_at),
            "acceptanceResult": row.acceptance_result, "acceptanceAt": _timestamp(row.acceptance_at),
            "acceptorUserAccountId": str(row.acceptor_user_account_id) if row.acceptor_user_account_id else None,
            "maintenancePlanId": str(row.maintenance_plan_id) if row.maintenance_plan_id is not None else None}


@bp.get("")
def list_orders():
    identity = require_user(INSTITUTION, CREW)
    scope, params = order_scope(identity)
    filters = [scope]
    state = request.args.get("orderStatus")
    if state is not None:
        filters.append("w.order_status=:state")
        params["state"] = choice(state, STATES)
    try:
        page = int(request.args.get("page", "1"))
        size = int(request.args.get("size", "50"))
    except ValueError:
        abort(422)
    if not 1 <= page <= 2_147_483_647 or not 1 <= size <= 100:
        abort(422)
    with app_database_engine().connect() as connection:
        rows = connection.execute(text(
            f"SELECT w.*, o.maintenance_plan_id {ORDER_SOURCE} "
            f"LEFT JOIN work_order_plan o USING (work_order_id) WHERE {' AND '.join(filters)} "
            "ORDER BY w.work_order_id DESC LIMIT :limit OFFSET :offset"
        ), params | {"limit": size, "offset": (page - 1) * size})
        return jsonify(items=[_order_summary(row) for row in rows], page=page, size=size)


@bp.get("/<identifier>")
def get_order(identifier: str):
    identity = require_user(INSTITUTION, CREW)
    scope, params = order_scope(identity)
    with app_database_engine().connect() as connection:
        row = connection.execute(text(
            f"SELECT w.*, o.maintenance_plan_id {ORDER_SOURCE} LEFT JOIN work_order_plan o USING (work_order_id) "
            f"WHERE w.work_order_id=:id AND {scope}"
        ), params | {"id": parse_id(identifier)}).first()
    if row is None:
        abort(404)
    return jsonify(_order_summary(row))


@bp.post("")
def create_order():
    actor = require_user(INSTITUTION)
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    required = {"greenSpaceId", "maintenanceTeamId", "workType", "dueAt"}
    if required - data.keys() or data.keys() - (required | {"maintenancePlanId"}):
        abort(422)
    occurred = order_clock()
    due = timestamp(data["dueAt"])
    if due < occurred.replace(tzinfo=None):
        abort(422)
    green = parse_id(data["greenSpaceId"])
    plan = None if data.get("maintenancePlanId") is None else parse_id(data["maintenancePlanId"])
    values = {"green": green, "team": parse_id(data["maintenanceTeamId"]),
              "type": choice(data["workType"], WORK_TYPES), "due": due, "district": institution_district()}
    with app_database_engine().begin() as connection:
        if connection.execute(text(
            f"SELECT 1 FROM green_space g WHERE green_space_id=:green AND {DISTRICT_FILTER} FOR SHARE"
        ), values).first() is None:
            abort(422)
        if connection.execute(text(
            "SELECT 1 FROM maintenance_team WHERE maintenance_team_id=:team FOR SHARE"
        ), values).first() is None:
            abort(422)
        if plan is not None:
            require_plan_for_order(connection, plan, green)
        order = connection.execute(text(
            "INSERT INTO work_order(green_space_id,maintenance_team_id,work_type,due_at) VALUES (:green,:team,:type,:due)"
        ), values).lastrowid
        if plan is not None:
            connection.execute(text("INSERT INTO work_order_plan(work_order_id,maintenance_plan_id) VALUES (:id,:plan)"),
                               {"id": order, "plan": plan})
        record_event(connection, operator_id=int(actor["userAccountId"]), occurred_at=occurred, action="CREATE",
                     object_type="work_order", object_id=order, changes={"order_status": "PENDING_DISPATCH"})
    return jsonify(workOrderId=str(order), orderStatus="PENDING_DISPATCH"), 201


@bp.post("/<identifier>/dispatch")
@bp.post("/<identifier>/accept-assignment")
def change_assignment(identifier: str):
    dispatching = request.path.endswith("/dispatch")
    actor = require_user(INSTITUTION if dispatching else CREW)
    require_csrf(request.headers.get("X-CSRF-Token"))
    order = parse_id(identifier)
    occurred = order_clock()
    now = occurred.replace(tzinfo=None)
    actor_id = int(actor["userAccountId"])
    state = "DISPATCHED" if dispatching else "IN_PROGRESS"
    with app_database_engine().begin() as connection:
        row = lock_order(connection, order, actor, crew_only=not dispatching)
        if dispatching:
            if row.order_status != "PENDING_DISPATCH" or now > row.due_at:
                abort(409)
            update = "UPDATE work_order SET order_status=:state,dispatched_at=:now WHERE work_order_id=:id"
        else:
            if row.order_status != "DISPATCHED" or row.dispatched_at is None or now < row.dispatched_at:
                abort(409)
            update = (
                "UPDATE work_order SET order_status=:state,assignment_accepted_at=:now,"
                "assignment_accepted_by=:actor WHERE work_order_id=:id"
            )
        connection.execute(text(update), {"id": order, "state": state, "now": now, "actor": actor_id})
        record_event(connection, operator_id=actor_id, occurred_at=occurred,
                     action="DISPATCH" if dispatching else "ACCEPT_ASSIGNMENT",
                     object_type="work_order", object_id=order, changes={"order_status": state})
    return jsonify(workOrderId=identifier, orderStatus=state)


@bp.post("/<identifier>/complete")
@bp.post("/<identifier>/submit-for-inspection")
def finish_order(identifier: str):
    actor = require_user(CREW)
    require_csrf(request.headers.get("X-CSRF-Token"))
    order = parse_id(identifier)
    completing = request.path.endswith("/complete")
    actor_id = int(actor["userAccountId"])
    occurred = order_clock()
    now = occurred.replace(tzinfo=None)
    with app_database_engine().begin() as connection:
        row = lock_order(connection, order, actor, crew_only=True)
        if completing:
            if row.order_status != "IN_PROGRESS":
                abort(409)
            last_end = connection.execute(text(
                "SELECT MAX(ended_at) FROM work_log WHERE work_order_id=:id"
            ), {"id": order}).scalar_one()
            if last_end is None or last_end > now:
                abort(409)
            update = "UPDATE work_order SET order_status='COMPLETED',completed_at=:now WHERE work_order_id=:id"
        else:
            if (row.order_status != "COMPLETED" or row.completed_at is None or row.completed_at > now
                    or row.inspection_submitted_at is not None or row.acceptance_result is not None):
                abort(409)
            if connection.execute(text(
                "SELECT 1 FROM work_log l JOIN attachment a ON a.work_log_id=l.work_log_id "
                "AND a.work_order_id=l.work_order_id "
                "WHERE l.work_order_id=:id AND a.context_kind='work_log' LIMIT 1"
            ), {"id": order}).first() is None:
                return jsonify(code="SITE_PHOTO_REQUIRED", message="提交验收前至少绑定一张本工单现场照片。",
                               requestId=g.request_id), 409
            update = ("UPDATE work_order SET inspection_submitted_at=:now,inspection_submitted_by=:actor "
                      "WHERE work_order_id=:id")
        connection.execute(text(update), {"id": order, "now": now, "actor": actor_id})
        record_event(connection, operator_id=actor_id, occurred_at=occurred,
                     action="COMPLETE" if completing else "SUBMIT_INSPECTION",
                     object_type="work_order", object_id=order, changes={"order_status": "COMPLETED"})
    if completing:
        return jsonify(workOrderId=identifier, orderStatus="COMPLETED", completedAt=_timestamp(now))
    return jsonify(workOrderId=identifier, orderStatus="COMPLETED", inspectionSubmittedAt=_timestamp(now))


@bp.post("/<identifier>/inspection")
def inspect_order(identifier: str):
    actor = require_user(INSTITUTION)
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    if data.keys() != {"acceptanceResult"}:
        abort(422)
    decision = choice(data["acceptanceResult"], ("PASS", "FAIL"))
    order = parse_id(identifier)
    actor_id = int(actor["userAccountId"])
    occurred = order_clock()
    now = occurred.replace(tzinfo=None)
    state = "ACCEPTED" if decision == "PASS" else "COMPLETED"
    with app_database_engine().begin() as connection:
        row = lock_order(connection, order, actor)
        if (row.order_status != "COMPLETED" or row.acceptance_result is not None
                or row.completed_at is None or row.inspection_submitted_at is None
                or now < max(row.completed_at, row.inspection_submitted_at)):
            abort(409)
        connection.execute(text(
            "UPDATE work_order SET order_status=:state,acceptance_result=:decision,"
            "acceptor_user_account_id=:actor,acceptance_at=:now WHERE work_order_id=:id"
        ), {"id": order, "state": state, "decision": decision, "actor": actor_id, "now": now})
        record_event(connection, operator_id=actor_id, occurred_at=occurred, action="INSPECT",
                     object_type="work_order", object_id=order,
                     changes={"order_status": state, "acceptance_result": decision})
    return jsonify(workOrderId=identifier, orderStatus=state, acceptanceResult=decision, acceptanceAt=_timestamp(now))


@bp.post("/<identifier>/reworks")
def start_rework(identifier: str):
    actor = require_user(INSTITUTION)
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    if "dueAt" not in data or data.keys() - {"dueAt", "maintenanceTeamId"}:
        abort(422)
    parent = parse_id(identifier)
    occurred = order_clock()
    due = timestamp(data["dueAt"])
    if due < occurred.replace(tzinfo=None):
        abort(422)
    with app_database_engine().begin() as connection:
        original = lock_order(connection, parent, actor)
        if original.order_status != "COMPLETED" or original.acceptance_result != "FAIL":
            abort(409)
        if connection.execute(text(
            "SELECT 1 FROM work_order WHERE active_rework_parent_id=:parent FOR UPDATE"
        ), {"parent": parent}).first() is not None:
            abort(409)
        team = original.maintenance_team_id
        if "maintenanceTeamId" in data:
            team = parse_id(data["maintenanceTeamId"])
            if connection.execute(text(
                "SELECT 1 FROM maintenance_team WHERE maintenance_team_id=:team FOR SHARE"
            ), {"team": team}).first() is None:
                abort(422)
        order = connection.execute(text(
            "INSERT INTO work_order(green_space_id,maintenance_team_id,parent_work_order_id,work_type,due_at) "
            "VALUES (:green,:team,:parent,:type,:due)"
        ), {"green": original.green_space_id, "team": team, "parent": parent,
            "type": original.work_type, "due": due}).lastrowid
        record_event(connection, operator_id=int(actor["userAccountId"]), occurred_at=occurred,
                     action="START_REWORK", object_type="work_order", object_id=order,
                     changes={"order_status": "PENDING_DISPATCH", "parent_work_order_id": parent})
    return jsonify(workOrderId=str(order), parentWorkOrderId=identifier, orderStatus="PENDING_DISPATCH"), 201


@bp.post("/<identifier>/void")
def void_order(identifier: str):
    actor = require_user(INSTITUTION)
    require_csrf(request.headers.get("X-CSRF-Token"))
    order = parse_id(identifier)
    with app_database_engine().begin() as connection:
        row = lock_order(connection, order, actor)
        if row.order_status not in ("PENDING_DISPATCH", "DISPATCHED"):
            abort(409)
        if connection.execute(text(
            "SELECT 1 FROM work_log WHERE work_order_id=:id LIMIT 1"
        ), {"id": order}).first() is not None:
            abort(409)
        connection.execute(text("UPDATE work_order SET order_status='VOID' WHERE work_order_id=:id"), {"id": order})
        record_event(connection, operator_id=int(actor["userAccountId"]), occurred_at=order_clock(),
                     action="VOID", object_type="work_order", object_id=order, changes={"order_status": "VOID"})
    return jsonify(workOrderId=identifier, orderStatus="VOID")
