"""Public account registration with an atomic fixed role assignment."""

import secrets

from flask import Blueprint, abort, current_app, jsonify, redirect, render_template, request, url_for
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from .access import PUBLIC
from .accounts import account_credentials
from .audit import record_event
from .auth import CSRF_COOKIE, cookie_token, password_hash, require_csrf, set_cookie
from .database import app_database_engine

bp = Blueprint("registration", __name__)


@bp.get("/auth/register")
def register_page():
    csrf = cookie_token(CSRF_COOKIE) or secrets.token_urlsafe(32)
    response = current_app.make_response(render_template("register.html", csrf=csrf))
    response.headers["Cache-Control"] = "no-store"
    set_cookie(response, CSRF_COOKIE, csrf)
    return response


@bp.post("/api/v1/auth/register")
@bp.post("/auth/register")
def register():
    is_api = request.path.startswith("/api/v1/")
    if is_api:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            abort(400)
        require_csrf(request.headers.get("X-CSRF-Token"))
        if data.keys() - {"username", "password"}:
            abort(422)
    else:
        data = request.form
        require_csrf(data.get("csrf_token"))
        if set(data) - {"username", "password", "csrf_token"}:
            abort(422)

    username, password = account_credentials(data)
    hashed = password_hash(password)
    try:
        with app_database_engine().begin() as connection:
            account_id = connection.execute(
                text("INSERT INTO user_account(username,password_hash) VALUES (:username,:password)"),
                {"username": username, "password": hashed},
            ).lastrowid
            role_id = connection.execute(
                text("SELECT role_id FROM role WHERE role_name=:name"), {"name": PUBLIC}
            ).scalar_one()
            connection.execute(
                text("INSERT INTO user_role(user_account_id,role_id) VALUES (:account,:role)"),
                {"account": account_id, "role": role_id},
            )
            record_event(
                connection, operator_id=account_id, occurred_at=current_app.extensions["clock"](),
                action="REGISTER", object_type="user_account", object_id=account_id,
                changes={"role_ids": [role_id]},
            )
    except IntegrityError as error:
        if error.orig.args[0] != 1062:
            raise
        abort(409)

    if is_api:
        return jsonify(userAccountId=str(account_id)), 201
    return redirect(url_for("auth.login_page"), code=303)
