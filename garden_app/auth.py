"""Authentication with transactional lockout and revocable server sessions."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
import re
import secrets

from flask import Blueprint, Response, abort, current_app, jsonify, redirect, render_template, request, url_for
from sqlalchemy import text
from werkzeug.security import check_password_hash, generate_password_hash

from .database import app_database_engine

bp = Blueprint("auth", __name__)
SESSION_COOKIE = "garden_session"
CSRF_COOKIE = "garden_csrf"
LOCK_PERIOD = timedelta(minutes=15)
IDLE_PERIOD = timedelta(minutes=30)
PASSWORD_METHOD = "pbkdf2:sha256:600000"
_dummy_password_hash = generate_password_hash(secrets.token_urlsafe(24), method=PASSWORD_METHOD)
_token_pattern = re.compile(r"[a-zA-Z0-9_-]{43}")


def password_hash(password: str) -> str:
    return generate_password_hash(password, method=PASSWORD_METHOD)


def utc_now() -> datetime:
    return current_app.extensions["clock"]().astimezone(UTC).replace(tzinfo=None)


def cookie_token(name: str) -> str | None:
    value = request.cookies.get(name, "")
    return value if _token_pattern.fullmatch(value) else None


def set_cookie(response: Response, name: str, value: str) -> None:
    response.set_cookie(
        name, value, httponly=True, samesite="Lax",
        secure=current_app.config["GARDEN_COOKIE_SECURE"],
    )


def require_csrf(candidate: str | None) -> None:
    expected = cookie_token(CSRF_COOKIE)
    if not expected or not isinstance(candidate, str) or not _token_pattern.fullmatch(candidate):
        abort(403)
    if not secrets.compare_digest(candidate, expected):
        abort(403)


def _check_input(username, password) -> tuple[str, str] | None:
    if not isinstance(username, str) or not isinstance(password, str):
        return None
    username = username.strip()
    if not username or len(username) > 64 or not password or len(password) > 1024:
        return None
    return username, password


def _new_session(username: str, password: str, previous_token: str | None) -> str | None:
    now = utc_now()
    with app_database_engine().begin() as connection:
        account = connection.execute(
            text("SELECT user_account_id, password_hash, is_enabled, failed_login_count, "
                 "lock_expires_at FROM user_account WHERE username=:username FOR UPDATE"),
            {"username": username},
        ).mappings().first()
        if not account or not account["is_enabled"]:
            check_password_hash(_dummy_password_hash, password)
            return None
        lock_end = account["lock_expires_at"]
        if lock_end is not None and lock_end > now:
            return None

        account_id = account["user_account_id"]
        if not check_password_hash(account["password_hash"], password):
            failures = 1 if lock_end is not None else account["failed_login_count"] + 1
            connection.execute(
                text("UPDATE user_account SET failed_login_count=:failures, lock_expires_at=:until "
                     "WHERE user_account_id=:id"),
                {"id": account_id, "failures": failures, "until": now + LOCK_PERIOD if failures >= 5 else None},
            )
            return None

        connection.execute(
            text("UPDATE user_account SET failed_login_count=0, lock_expires_at=NULL "
                 "WHERE user_account_id=:id"),
            {"id": account_id},
        )
        token = secrets.token_urlsafe(32)
        connection.execute(
            text("INSERT INTO auth_session(token_hash,user_account_id,created_at,last_activity_at) "
                 "VALUES (:token,:id,:now,:now)"),
            {"token": sha256(token.encode("ascii")).digest(), "id": account_id, "now": now},
        )
        if previous_token is not None:
            connection.execute(
                text("UPDATE auth_session SET revoked_at=:now "
                     "WHERE token_hash=:token AND revoked_at IS NULL"),
                {"now": now, "token": sha256(previous_token.encode("ascii")).digest()},
            )
        return token


def current_user() -> dict | None:
    token = cookie_token(SESSION_COOKIE)
    if token is None:
        return None
    now = utc_now()
    token_hash = sha256(token.encode("ascii")).digest()
    with app_database_engine().begin() as connection:
        session = connection.execute(
            text("SELECT s.user_account_id, s.last_activity_at, s.revoked_at, a.username, a.is_enabled, "
                 "a.maintenance_team_id "
                 "FROM auth_session s JOIN user_account a USING (user_account_id) "
                 "WHERE s.token_hash=:token FOR UPDATE"),
            {"token": token_hash},
        ).mappings().first()
        if not session or session["revoked_at"] is not None or not session["is_enabled"]:
            return None
        if now - session["last_activity_at"] >= IDLE_PERIOD:
            connection.execute(
                text("UPDATE auth_session SET revoked_at=:now WHERE token_hash=:token"),
                {"now": now, "token": token_hash},
            )
            return None
        connection.execute(
            text("UPDATE auth_session SET last_activity_at=:now WHERE token_hash=:token"),
            {"now": now, "token": token_hash},
        )
        roles = connection.execute(
            text("SELECT r.role_name FROM user_role u JOIN role r USING (role_id) "
                 "WHERE u.user_account_id=:id ORDER BY r.role_id"),
            {"id": session["user_account_id"]},
        ).scalars().all()
        team_id = session["maintenance_team_id"]
        return {
            "userAccountId": str(session["user_account_id"]), "username": session["username"],
            "roles": roles, "maintenanceTeamId": str(team_id) if team_id is not None else None,
        }


def _revoke_session() -> None:
    token = cookie_token(SESSION_COOKIE)
    if token is None:
        return
    with app_database_engine().begin() as connection:
        connection.execute(
            text("UPDATE auth_session SET revoked_at=:now WHERE token_hash=:token AND revoked_at IS NULL"),
            {"now": utc_now(), "token": sha256(token.encode("ascii")).digest()},
        )


@bp.get("/auth/login")
def login_page() -> Response:
    csrf = cookie_token(CSRF_COOKIE) or secrets.token_urlsafe(32)
    response = current_app.make_response(render_template("login.html", csrf=csrf))
    set_cookie(response, CSRF_COOKIE, csrf)
    return response


@bp.get("/api/v1/auth/csrf")
def csrf_token() -> Response:
    csrf = cookie_token(CSRF_COOKIE) or secrets.token_urlsafe(32)
    response = jsonify(csrfToken=csrf)
    response.headers["Cache-Control"] = "no-store"
    set_cookie(response, CSRF_COOKIE, csrf)
    return response


@bp.post("/api/v1/auth/login")
@bp.post("/auth/login")
def login() -> Response:
    is_api = request.path.startswith("/api/v1/")
    data = request.get_json(silent=True) if is_api else request.form
    if is_api and not isinstance(data, dict):
        abort(400)
    require_csrf(request.headers.get("X-CSRF-Token") if is_api else data.get("csrf_token"))
    credentials = _check_input(data.get("username"), data.get("password"))
    token = _new_session(*credentials, cookie_token(SESSION_COOKIE)) if credentials is not None else None
    if token is None:
        abort(401)
    response = jsonify(status="ok") if is_api else redirect(url_for("home"), code=303)
    set_cookie(response, SESSION_COOKIE, token)
    set_cookie(response, CSRF_COOKIE, secrets.token_urlsafe(32))
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.post("/api/v1/auth/logout")
@bp.post("/auth/logout")
def logout() -> Response:
    is_api = request.path.startswith("/api/v1/")
    require_csrf(request.headers.get("X-CSRF-Token") if is_api else request.form.get("csrf_token"))
    _revoke_session()
    response = jsonify(status="ok") if is_api else redirect(url_for("home"), code=303)
    response.delete_cookie(SESSION_COOKIE)
    response.delete_cookie(CSRF_COOKIE)
    return response


@bp.get("/api/v1/me")
def me() -> Response:
    user = current_user()
    if user is None:
        abort(401)
    response = jsonify(user)
    response.headers["Cache-Control"] = "no-store"
    return response
