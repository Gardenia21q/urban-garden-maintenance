"""HTML entry point for the authenticated course demonstration workflows."""

from flask import Blueprint, abort, current_app, jsonify, render_template
from sqlalchemy import text

from .access import ADMIN, CREW, FACILITY, INSTITUTION, PEST, RESOURCE, require_user
from .auth import CSRF_COOKIE, cookie_token
from .database import app_database_engine
from .maintenance_plans import institution_district

bp = Blueprint("operations", __name__)

OPERATIONS = {
    ADMIN: (
        ("查询角色", "GET", "/dictionaries/roles", None),
        ("查询后台账号", "GET", "/admin/accounts", None),
        ("开通后台账号", "POST", "/admin/accounts", {"username": "", "password": "", "roleIds": []}),
        ("新增养护单位", "POST", "/admin/dictionaries/maintenance-units", {"unitName": ""}),
        ("新增养护班组", "POST", "/admin/dictionaries/maintenance-teams", {"teamName": ""}),
        ("新增植物种类", "POST", "/admin/dictionaries/plant-species", {"speciesName": ""}),
        ("新增病虫害种类", "POST", "/admin/dictionaries/pest-species",
         {"chineseName": "", "occurrencePattern": "", "dangerGrade": "LIGHT"}),
        ("查询预警规则", "GET", "/pest-alert-rules", None),
    ),
    RESOURCE: (
        ("查询古树", "GET", "/ancient-trees", None),
    ),
    INSTITUTION: (
        ("查询养护计划", "GET", "/maintenance-plans", None),
        ("创建养护计划", "POST", "/maintenance-plans",
         {"greenSpaceId": "", "maintenanceTeamId": "", "workType": "PRUNE", "cycleType": "MONTH", "plannedHours": "4"}),
        ("审核养护计划", "POST", "/maintenance-plans/{id}/review", {"reviewStatus": "APPROVED"}),
        ("查询工单", "GET", "/work-orders", None),
        ("创建临时工单", "POST", "/work-orders", {"greenSpaceId": "", "maintenanceTeamId": "", "workType": "PRUNE", "dueAt": ""}),
        ("派发工单", "POST", "/work-orders/{id}/dispatch", None),
        ("验收工单", "POST", "/work-orders/{id}/inspection", {"acceptanceResult": "PASS"}),
        ("登记认养对象", "POST", "/admin/adoption-targets", {"targetType": "GREEN_SPACE", "targetId": ""}),
        ("查询反馈", "GET", "/admin/feedback", None),
        ("派发反馈", "POST", "/feedback/{id}/assignments", {"responsibleUnitName": ""}),
        ("登记反馈处理", "POST", "/feedback/{id}/handling-logs", {"handledAt": "", "handlingDetails": ""}),
        ("办结反馈", "POST", "/feedback/{id}/close", {"replyText": ""}),
        ("查询认养待审", "GET", "/admin/adoption-applications?reviewStatus=PENDING", None),
        ("审核认养", "POST", "/adoption-applications/{id}/review", {"reviewStatus": "APPROVED"}),
        ("签订认养协议", "POST", "/adoption-applications/{id}/agreement",
         {"effectiveStartDate": "", "effectiveEndDate": "", "fulfillmentCycle": "QUARTER"}),
        ("公示认养协议", "POST", "/adoption-agreements/{id}/publish", None),
    ),
    CREW: (
        ("查询本班组工单", "GET", "/work-orders", None),
        ("接单", "POST", "/work-orders/{id}/accept-assignment", None),
        ("上传现场照片", "UPLOAD", "/attachments", {"context": "work_log"}),
        ("登记作业", "POST", "/work-orders/{id}/work-logs",
         {"startedAt": "", "endedAt": "", "workDescription": "", "laborHours": "1", "materials": [], "attachmentId": None}),
        ("登记完工", "POST", "/work-orders/{id}/complete", None),
        ("提交验收", "POST", "/work-orders/{id}/submit-for-inspection", None),
    ),
    PEST: (
        ("查询植保监测", "GET", "/pest-monitoring", None),
        ("上报植保监测", "POST", "/pest-monitoring",
         {"greenSpaceId": "", "plantSpeciesId": "", "pestSpeciesId": "", "severity": "LIGHT", "observedAt": "", "affectedPlantCount": 1}),
        ("审核监测", "POST", "/pest-monitoring/{id}/review", {"reviewStatus": "APPROVED"}),
        ("查看年度植保趋势", "GET", "/reports/pest-trends", None),
    ),
    FACILITY: (
        ("查询灌溉设施", "GET", "/irrigation-facilities", None),
        ("登记设施", "POST", "/irrigation-facilities",
         {"greenSpaceId": "", "facilityType": "DRIP", "coverageAreaM2": "100", "commissionedAt": ""}),
        ("生成灌溉建议", "POST", "/irrigation-suggestions",
         {"irrigationFacilityId": "", "soilMoisturePct": "25", "forecastRainMm": "0", "inputSource": "SYNTHETIC"}),
        ("确认灌溉建议", "POST", "/irrigation-suggestions/{id}/confirm", None),
        ("登记实际灌溉", "POST", "/irrigation-logs",
         {"irrigationFacilityId": "", "irrigationSuggestionId": None, "startedAt": "", "endedAt": "",
          "irrigationMethod": "滴灌", "waterSourceType": "RECLAIMED", "waterVolumeM3": "1"}),
        ("查看月度用水", "GET", "/reports/water-use", None),
    ),
}


WORKSPACES = {
    "accounts": ("账号与角色", "查看后台账号和七个系统角色", (ADMIN,)),
    "orders": ("养护工单", "派发工单、班组作业与验收工单", (INSTITUTION, CREW)),
    "pest": ("植保监测", "上报植保监测、审核与查看预警", (PEST,)),
    "irrigation": ("灌溉登记", "生成和确认建议，登记实际用水", (FACILITY,)),
    "adoption": ("认养办理", "登记对象、审核申请、签约公示及登记履约", (INSTITUTION,)),
    "feedback": ("反馈办理", "派发问题、记录处置并回复办结", (INSTITUTION,)),
}


@bp.get("/operations")
@bp.get("/operations/<workspace>")
def index(workspace=None):
    identity = require_user(*OPERATIONS)
    workspaces = {key: item[:2] for key, item in WORKSPACES.items()
                  if not set(item[2]).isdisjoint(identity["roles"])}
    if workspace is not None:
        if workspace not in WORKSPACES:
            abort(404)
        require_user(*WORKSPACES[workspace][2])
    response = current_app.make_response(render_template(
        "workspace.html", workspaces=workspaces, active=workspace,
        csrf=cookie_token(CSRF_COOKIE), identity=identity,
        can_open_resources=RESOURCE in identity["roles"] or INSTITUTION in identity["roles"],
    ))
    response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.get("/api/v1/operations/green-space-options")
def green_space_options():
    require_user(INSTITUTION, PEST, FACILITY)
    with app_database_engine().connect() as connection:
        rows = connection.execute(text(
            "SELECT green_space_id, name FROM green_space "
            "WHERE CAST(district_name AS BINARY)=CAST(:district AS BINARY) ORDER BY name, green_space_id"
        ), {"district": institution_district()})
        response = jsonify(items=[{"greenSpaceId": str(row.green_space_id), "name": row.name} for row in rows])
    response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.get("/operations/advanced")
def advanced():
    identity = require_user(*OPERATIONS)
    operations = [operation for role in identity["roles"] for operation in OPERATIONS.get(role, ())]
    response = current_app.make_response(render_template(
        "operations.html", operations=operations, csrf=cookie_token(CSRF_COOKIE),
    ))
    response.headers["Cache-Control"] = "private, no-store"
    return response
