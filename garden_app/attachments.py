"""Private photo staging and transaction-bound attachment claims."""

from datetime import timedelta
from io import BytesIO
from pathlib import Path
import re
from uuid import uuid4

import click
from flask import Blueprint, abort, current_app, jsonify, request, send_file
from flask.cli import with_appcontext
from PIL import Image, ImageOps
from sqlalchemy import text
from sqlalchemy.engine import Connection

from .access import CREW, INSTITUTION, PEST, PUBLIC, require_user, require_work_order_scope
from .accounts import parse_id
from .auth import require_csrf, utc_now
from .database import app_database_engine

bp = Blueprint("attachments", __name__, url_prefix="/api/v1/attachments")
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 16_000_000
STAGING_PERIOD = timedelta(hours=24)
CONTEXTS = {"work_log": CREW, "pest_monitoring": PEST, "public_feedback": PUBLIC}
FORMAT_MEDIA = {"JPEG": "image/jpeg", "PNG": "image/png"}
_attachment_key = re.compile("[a-f0-9]{32}")
_unclaimed = "work_log_id IS NULL AND pest_monitoring_id IS NULL AND public_feedback_id IS NULL"


def _root() -> Path:
    return Path(current_app.config["GARDEN_ATTACHMENT_DIR"]).resolve()


def _key(value: str) -> str:
    if not _attachment_key.fullmatch(value):
        abort(404)
    return value


def _read_image(stream) -> tuple[bytes, str]:
    raw = stream.read(MAX_IMAGE_BYTES + 1)
    if len(raw) > MAX_IMAGE_BYTES:
        abort(413)
    try:
        with Image.open(BytesIO(raw), formats=tuple(FORMAT_MEDIA)) as image:
            kind = image.format
            if image.width * image.height > MAX_PIXELS or getattr(image, "is_animated", False):
                abort(422)
            image.verify()
        with Image.open(BytesIO(raw), formats=tuple(FORMAT_MEDIA)) as image:
            image = ImageOps.exif_transpose(image)
            mode = "RGBA" if kind == "PNG" and ("A" in image.mode or "transparency" in image.info) else "RGB"
            clean = image.convert(mode)
            clean.info.clear()
            output = BytesIO()
            clean.save(output, format=kind)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        abort(422)
    if output.tell() > MAX_IMAGE_BYTES:
        abort(413)
    return output.getvalue(), FORMAT_MEDIA[kind]


@bp.post("")
def upload():
    require_csrf(request.headers.get("X-CSRF-Token"))
    request.max_content_length = MAX_IMAGE_BYTES + 65536
    context = request.form.get("context")
    if context not in CONTEXTS or len(request.files.getlist("file")) != 1:
        abort(422)
    user = require_user(CONTEXTS[context])
    order = request.form.get("workOrderId")
    if context == "work_log":
        order = parse_id(order)
        with app_database_engine().connect() as connection:
            require_work_order_scope(connection, order, user, crew_only=True)
    elif order is not None:
        abort(422)
    image, media = _read_image(request.files["file"].stream)

    identifier = uuid4().hex
    root = _root()
    root.mkdir(parents=True, exist_ok=True)
    target = root / identifier
    file = target.open("xb")
    try:
        with file:
            file.write(image)
        with app_database_engine().begin() as connection:
            connection.execute(text(
                "INSERT INTO attachment(attachment_id,uploader_id,context_kind,media_type,created_at,work_order_id) "
                "VALUES (:id,:uploader,:kind,:media,:now,:order)"
            ), {"id": identifier, "uploader": user["userAccountId"], "kind": context,
                "media": media, "now": utc_now(), "order": order})
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return jsonify(attachmentId=identifier), 201


def claim_attachment(
    connection: Connection, *, identifier: str, context: str, record_id: int, user: dict,
) -> None:
    """Bind an upload in the business transaction.

    Feedback creation must pass its server-generated ID. Work-log photos may
    also be added to an existing record within the uploader's own crew.
    """
    if not connection.in_transaction():
        raise ValueError("Attachment binding requires the owning business transaction.")
    if CONTEXTS[context] not in user["roles"]:
        abort(403)
    record = connection.execute(text(
        "SELECT * FROM attachment WHERE attachment_id=:id AND context_kind=:kind "
        f"AND uploader_id=:uploader AND created_at>:cutoff AND {_unclaimed} FOR UPDATE"
    ), {"id": _key(identifier), "kind": context, "uploader": user["userAccountId"],
        "cutoff": utc_now() - STAGING_PERIOD}).mappings().first()
    if record is None:
        abort(404)
    if context == "work_log":
        order = connection.execute(text(
            "SELECT work_order_id FROM work_log WHERE work_log_id=:id"
        ), {"id": record_id}).scalar_one_or_none()
        if order is None or order != record["work_order_id"]:
            abort(404)
        require_work_order_scope(connection, order, user, crew_only=True)
    if context == "pest_monitoring" and connection.execute(text(
        "SELECT 1 FROM pest_monitoring WHERE pest_monitoring_id=:id AND observer_user_account_id=:uploader"
    ), {"id": record_id, "uploader": user["userAccountId"]}).first() is None:
        abort(404)
    connection.execute(
        text(f"UPDATE attachment SET {context}_id=:record WHERE attachment_id=:id"),
        {"id": identifier, "record": record_id},
    )


@bp.get("/<identifier>")
def download(identifier: str):
    user = require_user()
    with app_database_engine().connect() as connection:
        row = connection.execute(
            text(f"SELECT * FROM attachment WHERE attachment_id=:id AND NOT ({_unclaimed})"),
            {"id": _key(identifier)},
        ).mappings().first()
        if row is None:
            abort(404)
        roles = user["roles"]
        if row["work_log_id"] is not None:
            require_work_order_scope(connection, row["work_order_id"], user)
        elif row["pest_monitoring_id"] is not None:
            if PEST not in roles or connection.execute(text(
                "SELECT 1 FROM pest_monitoring m JOIN green_space g USING (green_space_id) "
                "WHERE m.pest_monitoring_id=:id AND CAST(g.district_name AS BINARY)=CAST(:district AS BINARY)"
            ), {"id": row["pest_monitoring_id"], "district": current_app.config["GARDEN_DISTRICT_NAME"] or None}
            ).first() is None:
                abort(404)
        elif row["public_feedback_id"] is not None and INSTITUTION not in roles:
            if PUBLIC not in roles or str(row["uploader_id"]) != user["userAccountId"]:
                abort(404)
    target = _root() / identifier
    if target.is_symlink() or not target.is_file():
        abort(404)
    media = row["media_type"]
    suffix = "png" if media == "image/png" else "jpg"
    response = send_file(target, mimetype=media, as_attachment=True, download_name=f"photo.{suffix}", etag=False)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@click.command("purge-staged-attachments")
@with_appcontext
def purge_staged() -> None:
    """Remove expired uploads which were never linked to a business record."""
    with app_database_engine().begin() as connection:
        identifiers = connection.execute(
            text(f"SELECT attachment_id FROM attachment WHERE created_at<=:cutoff AND {_unclaimed} FOR UPDATE"),
            {"cutoff": utc_now() - STAGING_PERIOD},
        ).scalars().all()
        if identifiers:
            connection.execute(text("DELETE FROM attachment WHERE attachment_id=:id"),
                               [{"id": identifier} for identifier in identifiers])
    root = _root()
    for identifier in identifiers:
        if _attachment_key.fullmatch(identifier):
            (root / identifier).unlink(missing_ok=True)
    click.echo(f"Removed {len(identifiers)} expired upload(s).")
