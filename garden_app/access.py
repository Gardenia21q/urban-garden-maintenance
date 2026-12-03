"""Application role and work-order scope checks."""

from flask import abort, current_app
from sqlalchemy import text
from sqlalchemy.engine import Connection

from .auth import current_user

ADMIN = "系统管理员"
CREW = "养护班组长"
INSTITUTION = "园林管理机构人员"
PUBLIC = "公众用户"
RESOURCE = "绿地资源管理员"
PEST = "植保技术员"
FACILITY = "设施运维人员"


def require_user(*roles: str) -> dict:
    user = current_user()
    if user is None:
        abort(401)
    if roles and set(roles).isdisjoint(user["roles"]):
        abort(403)
    return user


def require_work_order_scope(connection: Connection, work_order_id: int, user: dict, *, crew_only: bool = False) -> None:
    """Apply object scope after the command-specific role check."""
    order = connection.execute(
        text("SELECT w.maintenance_team_id,g.district_name FROM work_order w "
             "JOIN green_space g USING (green_space_id) WHERE work_order_id=:id"),
        {"id": work_order_id},
    ).first()
    if order is None:
        abort(404)
    if (not crew_only and INSTITUTION in user["roles"]
            and order.district_name == current_app.config["GARDEN_DISTRICT_NAME"]):
        return
    if CREW not in user["roles"] or str(order.maintenance_team_id) != user["maintenanceTeamId"]:
        abort(404)
