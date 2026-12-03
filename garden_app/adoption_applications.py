"""Let public users submit and inspect only their own adoption applications."""

from datetime import UTC
from decimal import Decimal

from flask import Blueprint, abort, current_app, jsonify, redirect, render_template, request, url_for
from sqlalchemy import text

from .access import INSTITUTION, PUBLIC, require_user
from .accounts import parse_id
from .audit import record_event
from .auth import CSRF_COOKIE, cookie_token, current_user, require_csrf
from .database import app_database_engine
from .maintenance_plans import institution_district
from .public_catalog import TARGET_JOINS, TARGET_SCOPE, TARGET_TYPES, load_target
from .resource_input import choice, fixed, required_text, unsigned

bp = Blueprint("adoption_applications", __name__)


@bp.after_request
def _private_response(response):
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _application(row, *, detail=False):
    result = {
        "adoptionApplicationId": str(row.adoption_application_id), "targetType": row.target_type,
        "targetId": str(row.target_id), "applicantType": row.applicant_type, "applicantName": row.applicant_name,
        "requestedTermYears": row.requested_term_years, "requestedAmount": str(row.requested_amount),
        "appliedAt": row.applied_at.replace(tzinfo=UTC).isoformat(), "reviewStatus": row.review_status,
        "reviewedAt": row.reviewed_at.replace(tzinfo=UTC).isoformat() if row.reviewed_at is not None else None,
    }
    if detail:
        result["contactInfo"] = row.contact_info
    return result


@bp.get("/api/v1/adoption-applications")
@bp.get("/adoption-applications")
def list_applications():
    identity = require_user(PUBLIC)
    with app_database_engine().connect() as connection:
        rows = connection.execute(text(
            "SELECT * FROM adoption_application WHERE applicant_user_account_id=:owner "
            "ORDER BY adoption_application_id DESC LIMIT 100"
        ), {"owner": identity["userAccountId"]})
        items = [_application(row) for row in rows]
    if request.path.startswith("/api/"):
        return jsonify(items=items)
    return render_template("adoption_application_list.html", items=items)


@bp.get("/api/v1/adoption-applications/<identifier>")
@bp.get("/adoption-applications/<identifier>")
def read_application(identifier: str):
    identity = require_user(PUBLIC, INSTITUTION)
    params = {"id": parse_id(identifier), "owner": identity["userAccountId"]}
    with app_database_engine().connect() as connection:
        row = connection.execute(text(
            "SELECT * FROM adoption_application WHERE adoption_application_id=:id"
        ), params).first()
        if row is None:
            abort(404)
        is_owner = PUBLIC in identity["roles"] and str(row.applicant_user_account_id) == params["owner"]
        if not is_owner and (INSTITUTION not in identity["roles"]
                             or load_target(connection, row.target_type, row.target_id) is None):
            abort(404)
    item = _application(row, detail=True)
    if request.path.startswith("/api/"):
        return jsonify(item)
    return render_template("adoption_application_detail.html", item=item)


@bp.get("/adoption-applications/new")
def application_form():
    identity = current_user()
    if identity is None:
        return redirect(url_for("auth.login_page"))
    if PUBLIC not in identity["roles"]:
        abort(403)
    kind = choice(request.args.get("targetType"), TARGET_TYPES)
    target = parse_id(request.args.get("targetId"))
    with app_database_engine().connect() as connection:
        if load_target(connection, kind, target) is None:
            abort(404)
    return render_template("adoption_application_form.html", target_type=kind, target_id=target,
                           csrf=cookie_token(CSRF_COOKIE))


@bp.post("/api/v1/adoption-applications")
@bp.post("/adoption-applications")
def submit_application():
    identity = require_user(PUBLIC)
    is_api = request.path.startswith("/api/")
    if is_api:
        require_csrf(request.headers.get("X-CSRF-Token"))
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            abort(400)
    else:
        data = request.form.to_dict()
        require_csrf(data.pop("csrf_token", None))
        try:
            data["requestedTermYears"] = int(data.get("requestedTermYears", ""))
        except ValueError:
            abort(422)
    if data.keys() != {"targetType", "targetId", "applicantType", "applicantName", "contactInfo",
                       "requestedTermYears", "requestedAmount"}:
        abort(422)
    kind = choice(data["targetType"], TARGET_TYPES)
    target = parse_id(data["targetId"])
    term = unsigned(data["requestedTermYears"], 65535)
    if term == 0:
        abort(422)
    occurred = current_app.extensions["clock"]().astimezone(UTC)
    owner = int(identity["userAccountId"])
    now = occurred.replace(tzinfo=None, microsecond=occurred.microsecond // 1000 * 1000)
    values = {"kind": kind, "target": target, "owner": owner, "when": now, "term": term,
              "applicant_type": choice(data["applicantType"], ("PERSON", "ORGANIZATION")),
              "name": required_text(data["applicantName"], 120), "contact": required_text(data["contactInfo"], 128),
              "amount": fixed(data["requestedAmount"], 12, 2, minimum=Decimal(0))}
    with app_database_engine().begin() as connection:
        if load_target(connection, kind, target) is None:
            abort(422)
        application = connection.execute(text(
            "INSERT INTO adoption_application(target_type,target_id,applicant_type,applicant_name,contact_info,"
            "requested_term_years,requested_amount,applied_at,applicant_user_account_id) "
            "VALUES (:kind,:target,:applicant_type,:name,:contact,:term,:amount,:when,:owner)"
        ), values).lastrowid
        record_event(connection, operator_id=owner, occurred_at=occurred, action="CREATE",
                     object_type="adoption_application", object_id=application, changes={"review_status": "PENDING"})
    if is_api:
        return jsonify(adoptionApplicationId=str(application), reviewStatus="PENDING"), 201
    return redirect(url_for("adoption_applications.read_application", identifier=application), code=303)


@bp.get("/api/v1/admin/adoption-applications")
def agency_queue():
    require_user(INSTITUTION)
    params = {"district": institution_district()}
    conditions = TARGET_SCOPE
    if "reviewStatus" in request.args:
        conditions += " AND x.review_status=:status"
        params["status"] = choice(request.args["reviewStatus"], ("PENDING", "APPROVED", "REJECTED"))
    try:
        page = int(request.args.get("page", "1"))
        size = int(request.args.get("size", "50"))
    except ValueError:
        abort(422)
    if not 1 <= page <= 2_147_483_647 or not 1 <= size <= 100:
        abort(422)
    with app_database_engine().connect() as connection:
        rows = connection.execute(text(
            "SELECT x.* FROM adoption_application x JOIN adoption_target a "
            "ON a.target_type=x.target_type AND a.target_id=x.target_id "
            f"{TARGET_JOINS} WHERE {conditions} ORDER BY x.adoption_application_id DESC LIMIT :limit OFFSET :offset"
        ), params | {"limit": size, "offset": (page - 1) * size})
        return jsonify(items=[_application(row) for row in rows], page=page, size=size)


@bp.post("/api/v1/adoption-applications/<identifier>/review")
def review_application(identifier: str):
    actor = require_user(INSTITUTION)
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    if data.keys() != {"reviewStatus"}:
        abort(422)
    decision = choice(data["reviewStatus"], ("APPROVED", "REJECTED"))
    application = parse_id(identifier)
    actor_id = int(actor["userAccountId"])
    occurred = current_app.extensions["clock"]().astimezone(UTC)
    now = occurred.replace(tzinfo=None, microsecond=occurred.microsecond // 1000 * 1000)
    with app_database_engine().begin() as connection:
        row = connection.execute(text(
            "SELECT target_type,target_id,review_status,applied_at FROM adoption_application "
            "WHERE adoption_application_id=:id FOR UPDATE"
        ), {"id": application}).first()
        if row is None or load_target(connection, row.target_type, row.target_id) is None:
            abort(404)
        if row.review_status != "PENDING" or now < row.applied_at:
            abort(409)
        connection.execute(text(
            "UPDATE adoption_application SET review_status=:decision,reviewer_user_account_id=:actor,reviewed_at=:now "
            "WHERE adoption_application_id=:id"
        ), {"id": application, "decision": decision, "actor": actor_id, "now": now})
        record_event(connection, operator_id=actor_id, occurred_at=occurred, action="REVIEW",
                     object_type="adoption_application", object_id=application, changes={"review_status": decision})
    return jsonify(adoptionApplicationId=identifier, reviewStatus=decision)
