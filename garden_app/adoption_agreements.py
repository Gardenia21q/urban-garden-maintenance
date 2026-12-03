"""Sign and publish adoption agreements with non-overlapping effective dates."""

from datetime import UTC, date
from decimal import Decimal

from flask import Blueprint, abort, current_app, jsonify, render_template, request
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from .access import INSTITUTION, PUBLIC, require_user
from .accounts import parse_id
from .audit import record_event
from .auth import require_csrf
from .database import app_database_engine
from .maintenance_plans import institution_district
from .public_catalog import TARGET_JOINS, TARGET_SCOPE, load_target, public_target
from .resource_input import choice, fixed

bp = Blueprint("adoption_agreements", __name__)


def parse_date(value) -> date:
    if not isinstance(value, str):
        abort(422)
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        abort(422)
    if parsed.isoformat() != value or parsed.year < 1000:
        abort(422)
    return parsed


def _readonly_response(contents: dict):
    response = jsonify(contents)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.get("/api/v1/adoption-applications/<identifier>/agreement")
def get_agreement(identifier: str):
    actor = require_user(PUBLIC, INSTITUTION)
    with app_database_engine().connect() as connection:
        row = connection.execute(text(
            "SELECT b.*,x.applicant_user_account_id,x.target_type,x.target_id FROM adoption_agreement b "
            "JOIN adoption_application x USING (adoption_application_id) WHERE x.adoption_application_id=:id"
        ), {"id": parse_id(identifier)}).first()
        if row is None:
            abort(404)
        is_owner = PUBLIC in actor["roles"] and str(row.applicant_user_account_id) == actor["userAccountId"]
        if not is_owner and (INSTITUTION not in actor["roles"]
                             or load_target(connection, row.target_type, row.target_id) is None):
            abort(404)
    return _readonly_response({
        "adoptionAgreementId": str(row.adoption_agreement_id), "targetType": row.target_type, "targetId": str(row.target_id),
        "signedAt": row.signed_at.replace(tzinfo=UTC).isoformat(), "agreedAmount": str(row.agreed_amount),
        "fulfillmentCycle": row.fulfillment_cycle, "publicationStatus": row.publication_status,
        "effectiveStartDate": row.effective_start_date.isoformat() if row.effective_start_date else None,
        "effectiveEndDate": row.effective_end_date.isoformat() if row.effective_end_date else None,
    })


@bp.post("/api/v1/adoption-applications/<identifier>/agreement")
def sign_agreement(identifier: str):
    identity = require_user(INSTITUTION)
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    fields = {"fulfillmentCycle", "effectiveStartDate", "effectiveEndDate"}
    if not fields <= data.keys() or data.keys() - (fields | {"agreedAmount"}):
        abort(422)
    start, end = parse_date(data["effectiveStartDate"]), parse_date(data["effectiveEndDate"])
    if start >= end:
        abort(422)
    cycle = choice(data["fulfillmentCycle"], ("YEAR", "QUARTER"))
    app_id = parse_id(identifier)
    occurred = current_app.extensions["clock"]().astimezone(UTC)
    try:
        with app_database_engine().begin() as connection:
            target = connection.execute(text(
                "SELECT target_type,target_id FROM adoption_application WHERE adoption_application_id=:id"
            ), {"id": app_id}).first()
            if target is None or load_target(connection, target.target_type, target.target_id, lock=True) is None:
                abort(404)
            app = connection.execute(text(
                "SELECT review_status,requested_amount FROM adoption_application "
                "WHERE adoption_application_id=:id FOR UPDATE"
            ), {"id": app_id}).one()
            if app.review_status != "APPROVED":
                abort(409)
            if connection.execute(text(
                "SELECT 1 FROM adoption_agreement b JOIN adoption_application x USING (adoption_application_id) "
                "WHERE x.target_type=:kind AND x.target_id=:target AND ("
                " x.adoption_application_id=:id OR b.effective_start_date IS NULL OR b.effective_end_date IS NULL "
                " OR (b.effective_start_date<:end AND b.effective_end_date>:start)) LIMIT 1 FOR UPDATE OF b"
            ), {"kind": target.target_type, "target": target.target_id, "id": app_id, "start": start, "end": end}
            ).first() is not None:
                abort(409)
            amount = app.requested_amount
            if "agreedAmount" in data:
                amount = fixed(data["agreedAmount"], 12, 2, minimum=Decimal(0))
            agreement = connection.execute(text(
                "INSERT INTO adoption_agreement(adoption_application_id,signed_at,agreed_amount,fulfillment_cycle,"
                "effective_start_date,effective_end_date) VALUES (:id,:signed,:amount,:cycle,:start,:end)"
            ), {"id": app_id, "signed": occurred.replace(tzinfo=None), "amount": amount, "cycle": cycle,
                "start": start, "end": end}).lastrowid
            record_event(connection, operator_id=int(identity["userAccountId"]), occurred_at=occurred, action="SIGN",
                         object_type="adoption_agreement", object_id=agreement, changes={"publication_status": "UNPUBLISHED"})
    except IntegrityError as error:
        if error.orig.args[0] != 1062:
            raise
        abort(409)
    return jsonify(adoptionAgreementId=str(agreement), publicationStatus="UNPUBLISHED", agreedAmount=f"{amount:.2f}"), 201


@bp.post("/api/v1/adoption-agreements/<identifier>/publish")
def publish_agreement(identifier: str):
    identity = require_user(INSTITUTION)
    require_csrf(request.headers.get("X-CSRF-Token"))
    agreement = parse_id(identifier)
    occurred = current_app.extensions["clock"]().astimezone(UTC)
    with app_database_engine().begin() as connection:
        row = connection.execute(text(
            "SELECT b.publication_status,b.effective_start_date,b.effective_end_date,x.target_type,x.target_id "
            "FROM adoption_agreement b JOIN adoption_application x USING (adoption_application_id) "
            "WHERE b.adoption_agreement_id=:id FOR UPDATE OF b"
        ), {"id": agreement}).first()
        if row is None or load_target(connection, row.target_type, row.target_id) is None:
            abort(404)
        if row.publication_status != "UNPUBLISHED" or row.effective_start_date is None or row.effective_end_date is None:
            abort(409)
        connection.execute(text(
            "UPDATE adoption_agreement SET publication_status='PUBLISHED' WHERE adoption_agreement_id=:id"
        ), {"id": agreement})
        record_event(connection, operator_id=int(identity["userAccountId"]), occurred_at=occurred, action="PUBLISH",
                     object_type="adoption_agreement", object_id=agreement, changes={"publication_status": "PUBLISHED"})
    return jsonify(adoptionAgreementId=identifier, publicationStatus="PUBLISHED")


@bp.get("/api/v1/public/adoption-agreements")
@bp.get("/public/adoption-agreements")
def published_agreements():
    with app_database_engine().connect() as connection:
        rows = connection.execute(text(
            "SELECT a.target_type,a.target_id,g.name,t.species_name,f.facility_type,b.effective_start_date,"
            "b.effective_end_date,b.fulfillment_cycle FROM adoption_agreement b "
            "JOIN adoption_application x USING (adoption_application_id) JOIN adoption_target a "
            "ON a.target_type=x.target_type AND a.target_id=x.target_id "
            f"{TARGET_JOINS} WHERE {TARGET_SCOPE} AND b.publication_status='PUBLISHED' "
            "AND b.effective_start_date IS NOT NULL AND b.effective_end_date IS NOT NULL "
            "ORDER BY b.effective_start_date DESC,b.adoption_agreement_id DESC LIMIT 100"
        ), {"district": institution_district()})
        items = [
            public_target(row) | {"effectiveStartDate": row.effective_start_date.isoformat(),
                                  "effectiveEndDate": row.effective_end_date.isoformat(),
                                  "fulfillmentCycle": row.fulfillment_cycle}
            for row in rows
        ]
    if request.path.startswith("/api/"):
        return jsonify(items=items)
    return render_template("public_adoption_agreements.html", items=items)
