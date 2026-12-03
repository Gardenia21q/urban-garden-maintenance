"""Account provisioning and role assignment for system administrators."""

from datetime import UTC, datetime
import re

import click
from flask import Blueprint, abort, current_app, jsonify, request
from flask.cli import with_appcontext
from sqlalchemy import bindparam, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from .access import ADMIN, CREW, require_user
from .audit import record_event
from .auth import password_hash, require_csrf
from .database import app_database_engine

bp = Blueprint("accounts", __name__, url_prefix="/api/v1/admin/accounts")
_id_pattern = re.compile(r"[1-9][0-9]{0,19}")


def parse_id(value) -> int:
    if not isinstance(value, str) or not _id_pattern.fullmatch(value) or int(value) >= 2**64:
        abort(422)
    return int(value)


def _timestamp() -> datetime:
    return current_app.extensions["clock"]().astimezone(UTC)


def account_credentials(data: dict) -> tuple[str, str]:
    login, password = data.get("username"), data.get("password")
    if not isinstance(login, str) or not isinstance(password, str):
        abort(422)
    login = login.strip()
    if not 1 <= len(login) <= 64 or not 1 <= len(password) <= 1024:
        abort(422)
    return login, password


def _assignment(connection: Connection, data: dict) -> tuple[list[int], int | None]:
    raw_roles = data.get("roleIds")
    if not isinstance(raw_roles, list) or not 1 <= len(raw_roles) <= 7:
        abort(422)
    role_ids = sorted({parse_id(role_id) for role_id in raw_roles})
    roles = connection.execute(
        text("SELECT role_name FROM role WHERE role_id IN :ids")
        .bindparams(bindparam("ids", expanding=True)),
        {"ids": role_ids},
    ).scalars().all()
    if len(roles) != len(role_ids):
        abort(422)
    raw_team = data.get("maintenanceTeamId")
    team_id = None if raw_team is None else parse_id(raw_team)
    if (CREW in roles) != (team_id is not None):
        abort(422)
    if team_id is not None and connection.execute(
        text("SELECT 1 FROM maintenance_team WHERE maintenance_team_id=:id"), {"id": team_id}
    ).scalar_one_or_none() is None:
        abort(422)
    return role_ids, team_id


def _set_roles(connection: Connection, account_id: int, role_ids: list[int]) -> None:
    connection.execute(text("DELETE FROM user_role WHERE user_account_id=:id"), {"id": account_id})
    connection.execute(
        text("INSERT INTO user_role(user_account_id,role_id) VALUES (:id,:role)"),
        [{"id": account_id, "role": role} for role in role_ids],
    )


def _audit(connection: Connection, admin: dict, action: str, account_id: int, changes: dict) -> None:
    record_event(
        connection, operator_id=int(admin["userAccountId"]), occurred_at=_timestamp(),
        action=action, object_type="user_account", object_id=account_id, changes=changes,
    )


def _lock_account(connection: Connection, account_id: int) -> None:
    if connection.execute(
        text("SELECT 1 FROM user_account WHERE user_account_id=:id FOR UPDATE"),
        {"id": account_id},
    ).scalar_one_or_none() is None:
        abort(404)


def _body() -> dict:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    return data


@bp.get("")
def list_accounts():
    require_user(ADMIN)
    with app_database_engine().connect() as connection:
        rows = connection.execute(text(
            "SELECT user_account_id, username, is_enabled, maintenance_team_id "
            "FROM user_account ORDER BY user_account_id LIMIT 100"
        )).mappings()
        items = [{
            "userAccountId": str(row["user_account_id"]), "username": row["username"],
            "isEnabled": bool(row["is_enabled"]),
            "maintenanceTeamId": str(row["maintenance_team_id"]) if row["maintenance_team_id"] is not None else None,
        } for row in rows]
    return jsonify(items=items)


@bp.post("")
def create_account():
    admin = require_user(ADMIN)
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = _body()
    username, password = account_credentials(data)
    hashed = password_hash(password)
    try:
        with app_database_engine().begin() as connection:
            roles, team = _assignment(connection, data)
            account_id = connection.execute(
                text("INSERT INTO user_account(username,password_hash,maintenance_team_id) "
                     "VALUES (:name,:hash,:team)"),
                {"name": username, "hash": hashed, "team": team},
            ).lastrowid
            _set_roles(connection, account_id, roles)
            _audit(connection, admin, "CREATE", account_id, {"role_ids": roles, "maintenance_team_id": team})
    except IntegrityError as error:
        if error.orig.args[0] != 1062:
            raise
        abort(409)
    return jsonify(userAccountId=str(account_id)), 201


@bp.put("/<account_id>/roles")
def assign_roles(account_id: str):
    admin = require_user(ADMIN)
    require_csrf(request.headers.get("X-CSRF-Token"))
    identifier = parse_id(account_id)
    data = _body()
    with app_database_engine().begin() as connection:
        _lock_account(connection, identifier)
        roles, team = _assignment(connection, data)
        connection.execute(
            text("UPDATE user_account SET maintenance_team_id=:team WHERE user_account_id=:id"),
            {"id": identifier, "team": team},
        )
        _set_roles(connection, identifier, roles)
        _audit(connection, admin, "ROLE_ASSIGN", identifier, {"role_ids": roles, "maintenance_team_id": team})
    return jsonify(userAccountId=account_id)


@bp.post("/<account_id>/disable")
def disable_account(account_id: str):
    admin = require_user(ADMIN)
    require_csrf(request.headers.get("X-CSRF-Token"))
    identifier = parse_id(account_id)
    with app_database_engine().begin() as connection:
        _lock_account(connection, identifier)
        updated = connection.execute(
            text("UPDATE user_account SET is_enabled=0 WHERE user_account_id=:id AND is_enabled=1"),
            {"id": identifier},
        )
        if updated.rowcount:
            connection.execute(
                text("UPDATE auth_session SET revoked_at=:now WHERE user_account_id=:id AND revoked_at IS NULL"),
                {"id": identifier, "now": _timestamp().replace(tzinfo=None)},
            )
            _audit(connection, admin, "DISABLE", identifier, {"is_enabled": False})
    return jsonify(userAccountId=account_id, isEnabled=False)


@click.command("bootstrap-admin")
@click.option("--username", prompt=True)
@click.password_option()
@with_appcontext
def bootstrap_admin(username: str, password: str) -> None:
    """Create the first administrator in a migrated database."""
    username = username.strip()
    if not 1 <= len(username) <= 64 or not 1 <= len(password) <= 1024:
        raise click.ClickException("Invalid account credentials.")
    try:
        with app_database_engine().begin() as connection:
            role_id = connection.execute(
                text("SELECT role_id FROM role WHERE role_name=:role FOR UPDATE"), {"role": ADMIN}
            ).scalar_one()
            existing = connection.execute(
                text("SELECT user_account_id FROM user_role WHERE role_id=:id LIMIT 1"), {"id": role_id}
            ).scalar_one_or_none()
            if existing is not None:
                raise click.ClickException("An administrator is already assigned.")
            new_id = connection.execute(
                text("INSERT INTO user_account(username,password_hash) VALUES (:name,:hash)"),
                {"name": username, "hash": password_hash(password)},
            ).lastrowid
            _set_roles(connection, new_id, [role_id])
            _audit(connection, {"userAccountId": str(new_id)}, "CREATE", new_id, {"role_ids": [role_id]})
    except IntegrityError:
        raise click.ClickException("Account creation failed. Check the username.") from None
    click.echo("Initial administrator created.")
