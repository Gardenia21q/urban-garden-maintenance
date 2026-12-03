"""Derive agreement-relative fulfillment periods and record work within them."""

from calendar import monthrange
from datetime import UTC, date

from flask import Blueprint, abort, current_app, jsonify, request
from sqlalchemy import text
from sqlalchemy.engine import Connection

from .access import INSTITUTION, PUBLIC, require_user
from .accounts import parse_id
from .audit import record_event
from .auth import require_csrf
from .database import app_database_engine
from .public_catalog import load_target
from .resource_input import choice, required_text, timestamp, unsigned
from .resource_ledger import LOCAL_TIME

bp = Blueprint("fulfillments", __name__, url_prefix="/api/v1/adoption-agreements")
CYCLE_MONTHS = {"YEAR": 12, "QUARTER": 3}


def _anniversary(origin: date, months: int) -> date:
    year, month = divmod(origin.year * 12 + origin.month - 1 + months, 12)
    if year > 9999:
        return date.max
    month += 1
    return date(year, month, min(origin.day, monthrange(year, month)[1]))


def fulfillment_period(start: date | None, end: date | None, cycle: str, day: date):
    if start is None or end is None or not start <= day < end:
        return None
    months_per_cycle = CYCLE_MONTHS[cycle]
    offset = ((day.year - start.year) * 12 + day.month - start.month) // months_per_cycle
    if day < _anniversary(start, offset * months_per_cycle):
        offset -= 1
    return offset + 1, _anniversary(start, offset * months_per_cycle), min(
        end, _anniversary(start, (offset + 1) * months_per_cycle),
    )


def _agreement(connection: Connection, identifier: int, identity: dict, *, lock=False):
    row = connection.execute(text(
        "SELECT b.effective_start_date,b.effective_end_date,b.fulfillment_cycle,x.applicant_user_account_id,"
        "x.target_type,x.target_id FROM adoption_agreement b JOIN adoption_application x USING (adoption_application_id) "
        "WHERE b.adoption_agreement_id=:id" + (" FOR UPDATE OF b" if lock else "")
    ), {"id": identifier}).first()
    if row is None:
        abort(404)
    owner = PUBLIC in identity["roles"] and str(row.applicant_user_account_id) == identity["userAccountId"]
    if (lock or not owner) and (INSTITUTION not in identity["roles"]
                               or load_target(connection, row.target_type, row.target_id) is None):
        abort(404)
    return row


@bp.get("/<identifier>/fulfillments")
def list_fulfillments(identifier: str):
    actor = require_user(PUBLIC, INSTITUTION)
    agreement = parse_id(identifier)
    with app_database_engine().connect() as connection:
        _agreement(connection, agreement, actor)
        rows = connection.execute(text(
            "SELECT * FROM fulfillment_log WHERE adoption_agreement_id=:id "
            "ORDER BY cycle_number,fulfilled_at,fulfillment_log_id"
        ), {"id": agreement})
        items = [{
            "fulfillmentLogId": str(row.fulfillment_log_id), "cycleNumber": row.cycle_number,
            "fulfilledAt": row.fulfilled_at.replace(tzinfo=UTC).isoformat(), "fulfillmentMethod": row.fulfillment_method,
            "fulfillmentDetails": row.fulfillment_details, "confirmerUserAccountId": str(row.confirmer_user_account_id),
        } for row in rows]
    response = jsonify(items=items)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.post("/<identifier>/fulfillments")
def record_fulfillment(identifier: str):
    actor = require_user(INSTITUTION)
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    required = {"fulfilledAt", "fulfillmentMethod", "fulfillmentDetails"}
    if not required <= data.keys() or data.keys() - (required | {"cycleNumber"}):
        abort(422)
    fulfilled = timestamp(data["fulfilledAt"])
    occurred = current_app.extensions["clock"]().astimezone(UTC)
    if fulfilled.year < 1000 or fulfilled > occurred.replace(tzinfo=None):
        abort(422)
    method = choice(data["fulfillmentMethod"], ("MONEY", "GOODS", "VOLUNTEER"))
    details = required_text(data["fulfillmentDetails"], 16000)
    agreement = parse_id(identifier)
    actor_id = int(actor["userAccountId"])
    with app_database_engine().begin() as connection:
        row = _agreement(connection, agreement, actor, lock=True)
        local_day = fulfilled.replace(tzinfo=UTC).astimezone(LOCAL_TIME).date()
        period = fulfillment_period(row.effective_start_date, row.effective_end_date, row.fulfillment_cycle, local_day)
        if period is None:
            abort(422)
        cycle_number, _, _ = period
        if "cycleNumber" in data and unsigned(data["cycleNumber"], 2**32 - 1) != cycle_number:
            abort(422)
        record = connection.execute(text(
            "INSERT INTO fulfillment_log(adoption_agreement_id,cycle_number,fulfilled_at,fulfillment_method,"
            "fulfillment_details,confirmer_user_account_id) VALUES (:agreement,:cycle,:at,:method,:details,:actor)"
        ), {"agreement": agreement, "cycle": cycle_number, "at": fulfilled, "method": method,
            "details": details, "actor": actor_id}).lastrowid
        record_event(connection, operator_id=actor_id, occurred_at=occurred, action="RECORD",
                     object_type="fulfillment_log", object_id=record, changes={})
    return jsonify(fulfillmentLogId=str(record), cycleNumber=cycle_number), 201
