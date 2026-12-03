"""Collect citizen feedback and record the agency's handling workflow."""

from datetime import UTC, timedelta
from decimal import Decimal
from hashlib import sha256
import unicodedata

from flask import Blueprint, abort, current_app, g, jsonify, redirect, render_template, request, url_for
from sqlalchemy import text

from .access import INSTITUTION, PUBLIC, require_user
from .accounts import parse_id
from .attachments import claim_attachment
from .audit import record_event
from .auth import CSRF_COOKIE, cookie_token, require_csrf
from .database import app_database_engine
from .resource_input import choice, fixed, required_text, timestamp

bp = Blueprint("feedback", __name__)
TYPES = ("FACILITY", "PEST", "SANITATION", "OTHER")


@bp.after_request
def private_response(response):
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _body():
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    return data


def _time():
    when = current_app.extensions["clock"]().astimezone(UTC)
    return when.replace(microsecond=when.microsecond // 1000 * 1000)


def _location_key(value):
    normalized = " ".join(unicodedata.normalize("NFKC", value).casefold().split())
    if not normalized:
        abort(422)
    return sha256(normalized.encode("utf-8")).digest()


@bp.get("/feedback/new")
def form():
    require_user(PUBLIC)
    return render_template("feedback.html", mode="new", csrf=cookie_token(CSRF_COOKIE))


@bp.post("/api/v1/feedback")
@bp.post("/feedback")
def submit_feedback():
    actor = require_user(PUBLIC)
    is_api = request.path.startswith("/api/")
    if is_api:
        data = _body()
    else:
        data = request.form.to_dict()
        require_csrf(data.pop("csrf_token", None))
    fields = {"reporterName", "contactInfo", "feedbackType", "locationDescription"}
    if not fields <= data.keys() or data.keys() - (fields | {"longitude", "latitude", "attachmentId"}):
        abort(422)
    location = required_text(data["locationDescription"], 500)
    lon, lat, attachment = data.get("longitude"), data.get("latitude"), data.get("attachmentId")
    if (lon is None) != (lat is None) or (attachment is not None and not isinstance(attachment, str)):
        abort(422)
    when = _time()
    now = when.replace(tzinfo=None)
    try:
        hours = int(current_app.config["GARDEN_FEEDBACK_DUPLICATE_HOURS"])
        cutoff = now - timedelta(hours=hours)
        if hours < 1 or cutoff.year < 1000:
            abort(503)
    except (ValueError, OverflowError):
        abort(503)
    owner = int(actor["userAccountId"])
    values = {"owner": owner, "kind": choice(data["feedbackType"], TYPES), "location": location,
              "key": _location_key(location), "name": required_text(data["reporterName"], 120),
              "contact": required_text(data["contactInfo"], 128), "now": now, "cutoff": cutoff,
              "lon": fixed(lon, 9, 6, minimum=Decimal(-180), maximum=Decimal(180)) if lon is not None else None,
              "lat": fixed(lat, 8, 6, minimum=Decimal(-90), maximum=Decimal(90)) if lat is not None else None}
    with app_database_engine().begin() as connection:
        connection.execute(text("SELECT 1 FROM user_account WHERE user_account_id=:owner FOR UPDATE"), values)
        duplicate = connection.execute(text(
            "SELECT 1 FROM public_feedback WHERE reporter_user_account_id=:owner AND feedback_type=:kind "
            "AND location_key=:key AND submitted_at BETWEEN :cutoff AND :now AND handling_status<>'CLOSED' LIMIT 1"
        ), values).first() is not None
        identifier = connection.execute(text(
            "INSERT INTO public_feedback(reporter_user_account_id,feedback_type,location_description,location_key,"
            "reporter_name,contact_info,submitted_at,longitude,latitude) "
            "VALUES (:owner,:kind,:location,:key,:name,:contact,:now,:lon,:lat)"
        ), values).lastrowid
        if attachment is not None:
            claim_attachment(connection, identifier=attachment, context="public_feedback", record_id=identifier, user=actor)
        record_event(connection, operator_id=owner, occurred_at=when, action="CREATE",
                     object_type="public_feedback", object_id=identifier, changes={"handling_status": "PENDING"})
    if is_api:
        return jsonify(publicFeedbackId=str(identifier), handlingStatus="PENDING", possibleDuplicate=duplicate), 201
    return redirect(url_for("feedback.feedback_detail", identifier=identifier, duplicate="1" if duplicate else None), 303)


def _summary(row):
    return {"publicFeedbackId": str(row.public_feedback_id), "feedbackType": row.feedback_type,
            "locationDescription": row.location_description, "handlingStatus": row.handling_status,
            "submittedAt": row.submitted_at.replace(tzinfo=UTC).isoformat()}


@bp.get("/api/v1/feedback")
@bp.get("/api/v1/admin/feedback")
@bp.get("/feedback")
def list_feedback():
    agency = request.path.endswith("/admin/feedback")
    actor = require_user(INSTITUTION if agency else PUBLIC)
    where = "" if agency else "WHERE reporter_user_account_id=:owner"
    with app_database_engine().connect() as connection:
        rows = connection.execute(text(
            f"SELECT public_feedback_id,feedback_type,location_description,handling_status,submitted_at "
            f"FROM public_feedback {where} ORDER BY public_feedback_id DESC LIMIT 100"
        ), {"owner": actor["userAccountId"]})
        items = [_summary(row) for row in rows]
    if not request.path.startswith("/api/"):
        return render_template("feedback.html", mode="list", items=items)
    return jsonify(items=items)


@bp.get("/api/v1/feedback/<identifier>")
@bp.get("/feedback/<identifier>")
def feedback_detail(identifier):
    actor = require_user(PUBLIC, INSTITUTION)
    item_id = parse_id(identifier)
    with app_database_engine().connect() as connection:
        row = connection.execute(text(
            "SELECT * FROM public_feedback WHERE public_feedback_id=:id "
            "AND (:agency=1 OR reporter_user_account_id=:owner)"
        ), {"id": item_id, "agency": INSTITUTION in actor["roles"], "owner": actor["userAccountId"]}).first()
        if row is None:
            abort(404)
        photo = connection.execute(text(
            "SELECT attachment_id FROM attachment WHERE public_feedback_id=:id ORDER BY attachment_id LIMIT 1"
        ), {"id": item_id}).scalar_one_or_none()
        handling_logs = None
        if INSTITUTION in actor["roles"] and request.path.startswith("/api/"):
            logs = connection.execute(text(
                "SELECT responsible_unit_name,handled_at,handling_details FROM feedback_handling_log "
                "WHERE public_feedback_id=:id ORDER BY handled_at,feedback_handling_log_id"
            ), {"id": item_id})
            handling_logs = [{"responsibleUnitName": log.responsible_unit_name,
                              "handledAt": log.handled_at.replace(tzinfo=UTC).isoformat(),
                              "handlingDetails": log.handling_details} for log in logs]
    item = _summary(row) | {"replyText": row.reply_text, "responsibleUnitName": row.responsible_unit_name,
                            "attachmentId": photo, "reporterName": row.reporter_name, "contactInfo": row.contact_info,
                            "longitude": str(row.longitude) if row.longitude is not None else None,
                            "latitude": str(row.latitude) if row.latitude is not None else None}
    if handling_logs is not None:
        item["handlingLogs"] = handling_logs
    if not request.path.startswith("/api/"):
        return render_template("feedback.html", mode="detail", item=item)
    return jsonify(item)


@bp.post("/api/v1/feedback/<identifier>/assignments")
@bp.post("/api/v1/feedback/<identifier>/handling-logs")
@bp.post("/api/v1/feedback/<identifier>/close")
def handle_feedback(identifier):
    actor = require_user(INSTITUTION)
    data = _body()
    feedback_id, when = parse_id(identifier), _time()
    command = request.path.rsplit("/", 1)[-1]
    params = {"id": feedback_id}
    with app_database_engine().begin() as connection:
        row = connection.execute(text(
            "SELECT handling_status,responsible_unit_name,submitted_at FROM public_feedback "
            "WHERE public_feedback_id=:id FOR UPDATE"
        ), params).first()
        if row is None:
            abort(404)
        if row.handling_status == "CLOSED":
            abort(409)
        status, log_id = "PROCESSING", None
        if command == "assignments":
            if data.keys() != {"responsibleUnitName"}:
                abort(422)
            unit = required_text(data["responsibleUnitName"], 120)
            connection.execute(text(
                "UPDATE public_feedback SET responsible_unit_name=:unit,handling_status='PROCESSING' WHERE public_feedback_id=:id"
            ), params | {"unit": unit})
            action = "ASSIGN"
        elif command == "handling-logs":
            if data.keys() != {"handledAt", "handlingDetails"}:
                abort(422)
            if row.responsible_unit_name is None:
                abort(409)
            handled = timestamp(data["handledAt"])
            if not row.submitted_at <= handled <= when.replace(tzinfo=None):
                abort(422)
            log_id = connection.execute(text(
                "INSERT INTO feedback_handling_log(public_feedback_id,responsible_unit_name,handled_at,handling_details) "
                "VALUES (:id,:unit,:at,:details)"
            ), params | {"unit": row.responsible_unit_name, "at": handled,
                         "details": required_text(data["handlingDetails"], 16000)}).lastrowid
            action = "RECORD_HANDLING"
        else:
            if data.keys() != {"replyText"}:
                abort(422)
            reply = required_text(data["replyText"], 16000)
            if connection.execute(text(
                "SELECT 1 FROM feedback_handling_log WHERE public_feedback_id=:id LIMIT 1"
            ), params).first() is None:
                return jsonify(code="HANDLING_LOG_REQUIRED", message="请先登记处理记录。", requestId=g.request_id), 422
            connection.execute(text(
                "UPDATE public_feedback SET handling_status='CLOSED',reply_text=:reply WHERE public_feedback_id=:id"
            ), params | {"reply": reply})
            status, action = "CLOSED", "CLOSE"
        record_event(connection, operator_id=int(actor["userAccountId"]), occurred_at=when, action=action,
                     object_type="public_feedback", object_id=feedback_id, changes={"handling_status": status})
    payload = {"publicFeedbackId": identifier, "handlingStatus": status}
    if log_id is not None:
        payload["feedbackHandlingLogId"] = str(log_id)
    return jsonify(payload), 201 if log_id is not None else 200
