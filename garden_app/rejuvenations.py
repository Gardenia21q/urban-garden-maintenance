"""Register and review ancient-tree rejuvenation records."""

from datetime import UTC

from flask import Blueprint, abort, current_app, jsonify, request
from sqlalchemy import text
from sqlalchemy.engine import Connection

from .access import RESOURCE, require_user
from .accounts import parse_id
from .ancient_trees import GROWTH
from .audit import record_event
from .auth import require_csrf
from .database import app_database_engine
from .resource_input import choice, required_text, timestamp

bp = Blueprint("rejuvenations", __name__, url_prefix="/api/v1")


def _body() -> dict:
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    return data


def _require_tree(connection: Connection, tree: int, *, lock: bool = False) -> None:
    suffix = " FOR SHARE" if lock else ""
    if connection.execute(
        text(f"SELECT 1 FROM ancient_tree WHERE ancient_tree_id=:tree{suffix}"), {"tree": tree}
    ).first() is None:
        abort(404)


@bp.get("/ancient-trees/<identifier>/rejuvenations")
def list_rejuvenations(identifier: str):
    require_user(RESOURCE)
    tree = parse_id(identifier)
    with app_database_engine().connect() as connection:
        _require_tree(connection, tree)
        rows = connection.execute(text(
            "SELECT tree_rejuvenation_id,treatment_plan,implementation_details,implemented_at,review_status "
            "FROM tree_rejuvenation WHERE ancient_tree_id=:tree ORDER BY implemented_at DESC,tree_rejuvenation_id DESC"
        ), {"tree": tree}).mappings()
        items = [
            {"rejuvenationId": str(row["tree_rejuvenation_id"]), "treatmentPlan": row["treatment_plan"],
             "implementationDetails": row["implementation_details"],
             "implementedAt": row["implemented_at"].replace(tzinfo=UTC).isoformat(),
             "reviewStatus": row["review_status"]}
            for row in rows
        ]
    return jsonify(items=items)


@bp.post("/ancient-trees/<identifier>/rejuvenations")
def register_rejuvenation(identifier: str):
    actor = require_user(RESOURCE)
    data = _body()
    if data.keys() != {"treatmentPlan", "implementationDetails", "implementedAt"}:
        abort(422)
    tree = parse_id(identifier)
    occurred = current_app.extensions["clock"]().astimezone(UTC)
    implemented = timestamp(data["implementedAt"])
    if implemented.year < 1000 or implemented > occurred.replace(tzinfo=None):
        abort(422)
    values = {
        "tree": tree, "implemented": implemented,
        "plan": required_text(data["treatmentPlan"], 16000),
        "details": required_text(data["implementationDetails"], 16000),
    }
    with app_database_engine().begin() as connection:
        _require_tree(connection, tree, lock=True)
        record = connection.execute(text(
            "INSERT INTO tree_rejuvenation(ancient_tree_id,treatment_plan,implementation_details,implemented_at) "
            "VALUES (:tree,:plan,:details,:implemented)"
        ), values).lastrowid
        record_event(connection, operator_id=int(actor["userAccountId"]), occurred_at=occurred, action="CREATE",
                     object_type="tree_rejuvenation", object_id=record, changes={"review_status": "PENDING"})
    return jsonify(rejuvenationId=str(record), reviewStatus="PENDING"), 201


@bp.post("/rejuvenations/<identifier>/review")
def review_rejuvenation(identifier: str):
    actor = require_user(RESOURCE)
    data = _body()
    if data.keys() - {"reviewStatus", "growthStatus"}:
        abort(422)
    decision = choice(data.get("reviewStatus"), ("APPROVED", "REJECTED"))
    changes = {"review_status": decision}
    if "growthStatus" in data:
        if decision != "APPROVED":
            abort(422)
        new_growth = choice(data["growthStatus"], GROWTH)
    else:
        new_growth = None
    record = parse_id(identifier)
    occurred = current_app.extensions["clock"]().astimezone(UTC)
    with app_database_engine().begin() as connection:
        row = connection.execute(text(
            "SELECT ancient_tree_id,review_status FROM tree_rejuvenation WHERE tree_rejuvenation_id=:id FOR UPDATE"
        ), {"id": record}).first()
        if row is None:
            abort(404)
        if row.review_status != "PENDING":
            abort(409)
        if new_growth is not None:
            tree = row.ancient_tree_id
            old_growth = connection.execute(text(
                "SELECT growth_status FROM ancient_tree WHERE ancient_tree_id=:tree FOR UPDATE"
            ), {"tree": tree}).scalar_one()
            connection.execute(text("UPDATE ancient_tree SET growth_status=:growth WHERE ancient_tree_id=:tree"),
                               {"growth": new_growth, "tree": tree})
            changes.update(prior_growth_status=old_growth, growth_status=new_growth)
        connection.execute(text("UPDATE tree_rejuvenation SET review_status=:state WHERE tree_rejuvenation_id=:id"),
                           {"id": record, "state": decision})
        record_event(connection, operator_id=int(actor["userAccountId"]), occurred_at=occurred, action="REVIEW",
                     object_type="tree_rejuvenation", object_id=record, changes=changes)
    return jsonify(rejuvenationId=identifier, reviewStatus=decision)
