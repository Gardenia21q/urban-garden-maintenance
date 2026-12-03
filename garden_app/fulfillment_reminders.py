"""Generate idempotent in-app reminders for unfulfilled active periods."""

from datetime import UTC, timedelta

import click
from flask import Blueprint, current_app, jsonify, render_template, request
from flask.cli import with_appcontext
from sqlalchemy import text

from .access import PUBLIC, require_user
from .database import app_database_engine
from .fulfillments import fulfillment_period
from .public_catalog import load_target
from .resource_ledger import LOCAL_TIME

bp = Blueprint("fulfillment_reminders", __name__)


@bp.get("/api/v1/adoption-reminders")
@bp.get("/adoption-reminders")
def list_reminders():
    owner = require_user(PUBLIC)
    today = current_app.extensions["clock"]().astimezone(LOCAL_TIME).date()
    with app_database_engine().connect() as connection:
        rows = connection.execute(text(
            "SELECT r.adoption_agreement_id,r.cycle_number,r.due_date,r.generated_at "
            "FROM fulfillment_reminder r JOIN adoption_agreement b USING (adoption_agreement_id) "
            "JOIN adoption_application x USING (adoption_application_id) "
            "WHERE x.applicant_user_account_id=:owner AND r.due_date>:today AND NOT EXISTS ("
            " SELECT 1 FROM fulfillment_log h WHERE h.adoption_agreement_id=r.adoption_agreement_id "
            " AND h.cycle_number=r.cycle_number) "
            "ORDER BY r.due_date,r.adoption_agreement_id"
        ), {"owner": owner["userAccountId"], "today": today})
        items = [{"adoptionAgreementId": str(row.adoption_agreement_id), "cycleNumber": row.cycle_number,
                  "dueDate": row.due_date.isoformat(), "generatedAt": row.generated_at.replace(tzinfo=UTC).isoformat()}
                 for row in rows]
    if request.path.startswith("/api/"):
        response = jsonify(items=items)
    else:
        response = current_app.make_response(render_template("fulfillment_reminders.html", items=items))
    response.headers["Cache-Control"] = "private, no-store"
    return response


@click.command("scan-fulfillment-reminders")
@with_appcontext
def scan_reminders():
    """Keep one reminder per period and leave completed periods alone."""
    try:
        lead = int(current_app.config["GARDEN_FULFILLMENT_LEAD_DAYS"])
        if not 1 <= lead <= 366:
            raise ValueError
    except ValueError:
        raise click.ClickException("GARDEN_FULFILLMENT_LEAD_DAYS must be from 1 to 366.") from None
    now = current_app.extensions["clock"]().astimezone(UTC)
    today = now.astimezone(LOCAL_TIME).date()
    engine = app_database_engine()
    with engine.connect() as connection:
        candidates = connection.execute(text(
            "SELECT adoption_agreement_id FROM adoption_agreement "
            "WHERE effective_start_date<=:today AND effective_end_date>:today ORDER BY adoption_agreement_id"
        ), {"today": today}).scalars().all()
    for agreement in candidates:
        with engine.begin() as connection:
            item = connection.execute(text(
                "SELECT b.effective_start_date,b.effective_end_date,b.fulfillment_cycle,"
                "x.applicant_user_account_id,x.target_type,x.target_id "
                "FROM adoption_agreement b JOIN adoption_application x USING (adoption_application_id) "
                "WHERE b.adoption_agreement_id=:id FOR UPDATE OF b"
            ), {"id": agreement}).first()
            if item is None or item.applicant_user_account_id is None:
                continue
            period = fulfillment_period(item.effective_start_date, item.effective_end_date, item.fulfillment_cycle, today)
            if period is None:
                continue
            cycle, _, due = period
            if not 0 < (due - today).days <= lead or load_target(connection, item.target_type, item.target_id) is None:
                continue
            values = {"agreement": agreement, "cycle": cycle, "due": due, "generated": now.replace(tzinfo=None)}
            if connection.execute(text(
                "SELECT 1 FROM fulfillment_log WHERE adoption_agreement_id=:agreement AND cycle_number=:cycle "
                "LIMIT 1 FOR SHARE"
            ), values).first() is not None:
                continue
            connection.execute(text(
                "INSERT INTO fulfillment_reminder(adoption_agreement_id,cycle_number,due_date,generated_at) "
                "VALUES (:agreement,:cycle,:due,:generated) "
                "ON DUPLICATE KEY UPDATE generated_at=fulfillment_reminder.generated_at"
            ), values)
    click.echo("Fulfillment reminders scanned.")
