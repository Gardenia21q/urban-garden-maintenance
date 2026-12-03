"""Read period-end team performance and persist due-order reminders."""

from datetime import date, datetime, time, timedelta, UTC
from decimal import Decimal

import click
from flask import Blueprint, abort, jsonify, request
from flask.cli import with_appcontext
from sqlalchemy import text

from .access import CREW, INSTITUTION, require_user
from .accounts import parse_id
from .database import app_database_engine
from .resource_ledger import LOCAL_TIME
from .work_orders import ORDER_SOURCE, _timestamp, order_clock, order_scope

bp = Blueprint("work_performance", __name__, url_prefix="/api/v1")
UNFINISHED = "w.order_status IN ('PENDING_DISPATCH','DISPATCHED','IN_PROGRESS') AND w.completed_at IS NULL"
UNACCEPTED = "w.order_status='DISPATCHED' AND w.assignment_accepted_at IS NULL"


def _date_arg(name: str) -> date:
    raw = request.args.get(name, "")
    try:
        parsed = date.fromisoformat(raw)
        if parsed.isoformat() != raw or not 1001 <= parsed.year <= 9998:
            abort(422)
        return parsed
    except ValueError:
        abort(422)


@bp.get("/reports/team-performance")
def performance():
    identity = require_user(INSTITUTION, CREW)
    scope, values = order_scope(identity)
    start, end = _date_arg("start"), _date_arg("end")
    if end < start:
        abort(422)
    utc_start = datetime.combine(start, time.min, LOCAL_TIME).astimezone(UTC).replace(tzinfo=None)
    utc_end = datetime.combine(end + timedelta(days=1), time.min, LOCAL_TIME).astimezone(UTC).replace(tzinfo=None)
    cutoff = min(utc_end - timedelta(milliseconds=1), order_clock().replace(tzinfo=None))
    team = request.args.get("maintenanceTeamId")
    team_filter = ""
    if team is not None:
        team_filter = "AND w.maintenance_team_id=:requested_team"
        values["requested_team"] = parse_id(team)
    values.update(start=utc_start, end=utc_end, cutoff=cutoff)
    with app_database_engine().connect() as connection:
        rows = connection.execute(text(
            "WITH eligible AS ("
            " SELECT w.work_order_id,w.maintenance_team_id,w.parent_work_order_id,w.completed_at,"
            f" w.acceptance_result,w.acceptance_at {ORDER_SOURCE} "
            f" WHERE {scope} {team_filter} AND w.due_at>=:start AND w.due_at<:end AND "
            " (w.order_status<>'VOID' OR EXISTS ("
            "   SELECT 1 FROM audit_event a WHERE a.object_type='work_order' AND a.action_type='VOID' "
            "   AND a.object_key=CAST(w.work_order_id AS CHAR) AND a.occurred_at>:cutoff))"
            "), hours AS ("
            " SELECT l.work_order_id,SUM(l.labor_hours) AS total_hours FROM work_log l "
            " JOIN eligible e USING (work_order_id) WHERE e.completed_at<=:cutoff AND l.ended_at<=:cutoff "
            " GROUP BY l.work_order_id"
            ") SELECT e.maintenance_team_id,t.team_name,e.parent_work_order_id IS NOT NULL AS is_rework,"
            " COUNT(*) AS due_count,"
            " SUM(CASE WHEN e.completed_at<=:cutoff THEN 1 ELSE 0 END) AS completed_count,"
            " SUM(CASE WHEN e.acceptance_result='PASS' AND e.acceptance_at<=:cutoff THEN 1 ELSE 0 END) AS pass_count,"
            " COUNT(h.total_hours) AS labor_sample_count,AVG(h.total_hours) AS average_hours "
            "FROM eligible e JOIN maintenance_team t USING (maintenance_team_id) LEFT JOIN hours h USING (work_order_id) "
            "GROUP BY e.maintenance_team_id,t.team_name,is_rework ORDER BY e.maintenance_team_id,is_rework"
        ), values)
        items = [{
            "maintenanceTeamId": str(row.maintenance_team_id), "teamName": row.team_name,
            "isRework": bool(row.is_rework), "dueCount": row.due_count,
            "completedCount": int(row.completed_count), "passedCount": int(row.pass_count),
            "completionRate": f"{Decimal(row.completed_count) / row.due_count:.4f}",
            "passRate": f"{Decimal(row.pass_count) / row.due_count:.4f}",
            "laborSampleCount": row.labor_sample_count,
            "averageLaborHours": f"{row.average_hours:.2f}" if row.average_hours is not None else None,
        } for row in rows]
    return jsonify(start=start.isoformat(), end=end.isoformat(), asOf=_timestamp(cutoff), items=items)


@bp.get("/work-orders/overdue")
def overdue():
    identity = require_user(INSTITUTION)
    scope, values = order_scope(identity)
    now = order_clock().replace(tzinfo=None)
    values.update(now=now, cutoff=now - timedelta(hours=24))
    with app_database_engine().connect() as connection:
        rows = connection.execute(text(
            "SELECT w.work_order_id,w.maintenance_team_id,w.due_at,w.dispatched_at,w.order_status,"
            f" w.due_at<:now AS is_overdue,({UNACCEPTED} AND w.dispatched_at<=:cutoff) AS assignment_due,"
            f" n.generated_at AS escalated_at,r.generated_at AS reminded_at {ORDER_SOURCE} "
            "LEFT JOIN work_order_notice n ON n.work_order_id=w.work_order_id AND n.notice_type='OVERDUE_ESCALATION' "
            "LEFT JOIN work_order_notice r ON r.work_order_id=w.work_order_id AND r.notice_type='ASSIGNMENT_REMINDER' "
            f"WHERE {scope} AND {UNFINISHED} "
            f"AND (w.due_at<:now OR ({UNACCEPTED} AND w.dispatched_at<=:cutoff)) "
            "ORDER BY w.due_at,w.work_order_id LIMIT 100"
        ), values)
        items = [{
            "workOrderId": str(row.work_order_id), "maintenanceTeamId": str(row.maintenance_team_id),
            "dueAt": _timestamp(row.due_at), "orderStatus": row.order_status, "isOverdue": bool(row.is_overdue),
            "isAssignmentReminderDue": bool(row.assignment_due), "escalatedAt": _timestamp(row.escalated_at),
            "assignmentRemindedAt": _timestamp(row.reminded_at) if row.assignment_due else None,
        } for row in rows]
    return jsonify(asOf=_timestamp(now), items=items)


@click.command("scan-work-order-notices")
@with_appcontext
def scan_notices():
    """Record newly due reminders without regenerating existing notices."""
    now = order_clock().replace(tzinfo=None)
    with app_database_engine().begin() as connection:
        connection.execute(text("CALL sp_scan_work_order_notices(:now)"), {"now": now})
    click.echo("Work order notices scanned.")
