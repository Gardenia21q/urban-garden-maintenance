"""Flask application entry point."""

import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from flask import Flask, Response, g, render_template, request
from werkzeug.exceptions import HTTPException, InternalServerError

from . import accounts, ancient_trees, attachments, audit_routes, auth, dictionaries, green_changes, green_spaces
from . import inventory, maintenance_plans, plant_configurations, registration, rejuvenations, resource_ledger, work_orders
from . import facility_inspections, irrigation_facilities, irrigation_logs, irrigation_suggestions
from . import pest_alerts, pest_monitoring, pest_treatments, pest_trends, water_reports, work_logs, work_performance
from . import adoption_agreements, adoption_applications, feedback, fulfillment_reminders, fulfillments, operations, public_catalog
from . import demo
from .access import INSTITUTION, PUBLIC, RESOURCE
from .config import PROFILES


ERRORS = {
    400: ("BAD_REQUEST", "请求格式有误。"),
    401: ("UNAUTHORIZED", "身份验证未通过。"),
    403: ("FORBIDDEN", "你没有权限访问该资源。"),
    404: ("NOT_FOUND", "找不到所请求的页面。"),
    405: ("METHOD_NOT_ALLOWED", "该地址不支持此请求方法。"),
    409: ("CONFLICT", "记录已存在或当前状态不支持该操作。"),
    413: ("PAYLOAD_TOO_LARGE", "上传文件超出大小限制。"),
    422: ("UNPROCESSABLE_ENTITY", "提交内容未通过业务校验。"),
    500: ("INTERNAL_SERVER_ERROR", "服务暂时无法完成请求，请稍后重试。"),
    503: ("SERVICE_UNAVAILABLE", "服务配置暂未就绪。"),
}


def create_app(
    profile_name: str | None = None, *, clock: Callable[[], datetime] | None = None
) -> Flask:
    """Create an application using the development or acceptance profile."""
    if profile_name is None:
        profile_name = os.environ.get("GARDEN_ENV", "acceptance")
    if profile_name not in PROFILES:
        raise ValueError("GARDEN_ENV must be development or acceptance.")

    app = Flask(__name__)
    app.config.from_mapping(PROFILES[profile_name])
    app.config["GARDEN_COOKIE_SECURE"] = os.environ.get("GARDEN_COOKIE_SECURE") == "1"
    app.config["GARDEN_ATTACHMENT_DIR"] = os.environ.get("GARDEN_ATTACHMENT_DIR") or Path(app.instance_path) / "attachments"
    app.config["GARDEN_DISTRICT_NAME"] = os.environ.get("GARDEN_DISTRICT_NAME", "").strip()
    app.config["GARDEN_REPEAT_PESTICIDE_DAYS"] = os.environ.get("GARDEN_REPEAT_PESTICIDE_DAYS", "7")
    app.config["GARDEN_IRRIGATION_SOIL_PCT"] = os.environ.get("GARDEN_IRRIGATION_SOIL_PCT", "30")
    app.config["GARDEN_IRRIGATION_RAIN_MM"] = os.environ.get("GARDEN_IRRIGATION_RAIN_MM", "5")
    app.config["GARDEN_IRRIGATION_INSPECTION_DAYS"] = os.environ.get("GARDEN_IRRIGATION_INSPECTION_DAYS", "7")
    app.config["GARDEN_FULFILLMENT_LEAD_DAYS"] = os.environ.get("GARDEN_FULFILLMENT_LEAD_DAYS", "7")
    app.config["GARDEN_FEEDBACK_DUPLICATE_HOURS"] = os.environ.get("GARDEN_FEEDBACK_DUPLICATE_HOURS", "24")
    app.extensions["clock"] = clock if clock is not None else lambda: datetime.now(UTC)
    app.register_blueprint(auth.bp)
    app.register_blueprint(accounts.bp)
    app.register_blueprint(audit_routes.bp)
    app.register_blueprint(registration.bp)
    app.register_blueprint(attachments.bp)
    app.register_blueprint(dictionaries.bp)
    app.register_blueprint(green_spaces.bp)
    app.register_blueprint(green_changes.bp)
    app.register_blueprint(plant_configurations.bp)
    app.register_blueprint(ancient_trees.bp)
    app.register_blueprint(rejuvenations.bp)
    app.register_blueprint(resource_ledger.bp)
    app.register_blueprint(inventory.bp)
    app.register_blueprint(maintenance_plans.bp)
    app.register_blueprint(work_orders.bp)
    app.register_blueprint(work_logs.bp)
    app.register_blueprint(work_performance.bp)
    app.register_blueprint(pest_monitoring.bp)
    app.register_blueprint(pest_alerts.bp)
    app.register_blueprint(pest_treatments.bp)
    app.register_blueprint(pest_trends.bp)
    app.register_blueprint(irrigation_facilities.bp)
    app.register_blueprint(irrigation_suggestions.bp)
    app.register_blueprint(irrigation_logs.bp)
    app.register_blueprint(facility_inspections.bp)
    app.register_blueprint(water_reports.bp)
    app.register_blueprint(public_catalog.bp)
    app.register_blueprint(adoption_applications.bp)
    app.register_blueprint(adoption_agreements.bp)
    app.register_blueprint(fulfillments.bp)
    app.register_blueprint(fulfillment_reminders.bp)
    app.register_blueprint(feedback.bp)
    app.register_blueprint(operations.bp)
    app.cli.add_command(accounts.bootstrap_admin)
    app.cli.add_command(demo.seed_demo)
    app.cli.add_command(attachments.purge_staged)
    app.cli.add_command(work_performance.scan_notices)
    app.cli.add_command(fulfillment_reminders.scan_reminders)

    @app.before_request
    def identify_request() -> None:
        g.request_id = uuid4().hex

    @app.after_request
    def add_request_id(response: Response) -> Response:
        response.headers["X-Request-ID"] = g.request_id
        return response

    @app.get("/")
    def home() -> str:
        identity = auth.current_user()
        csrf = auth.cookie_token(auth.CSRF_COOKIE) if identity else None
        roles = identity["roles"] if identity else ()
        return render_template("home.html", logout_csrf=csrf, can_read_green_spaces=(
            RESOURCE in roles or INSTITUTION in roles
        ), can_apply=PUBLIC in roles, can_operate=any(role in operations.OPERATIONS for role in roles))

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.errorhandler(HTTPException)
    def http_error(error: HTTPException) -> Response:
        response = error.get_response()
        status = response.status_code
        code, message = ERRORS.get(status, (f"HTTP_{status}", "请求无法完成。"))
        if request.path == "/api/v1" or request.path.startswith("/api/v1/"):
            response.set_data(
                app.json.dumps({"code": code, "message": message, "requestId": g.request_id})
            )
            response.mimetype = "application/json"
        else:
            response.set_data(
                render_template(
                    "error.html", status=status, message=message, request_id=g.request_id
                )
            )
            response.mimetype = "text/html"
        return response

    @app.errorhandler(Exception)
    def unexpected_error(error: Exception) -> Response:
        # External exceptions can contain credentials or connection parameters.
        app.logger.error("Request %s failed (%s).", g.request_id, type(error).__name__)
        return http_error(InternalServerError())

    return app
