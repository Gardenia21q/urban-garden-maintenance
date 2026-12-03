const config = JSON.parse(document.querySelector("#workspace-config").textContent);
const content = document.querySelector("#workspace-content");
const statusLine = document.querySelector("#workspace-status");
const roles = {
  agency: config.roles.includes("园林管理机构人员"),
  crew: config.roles.includes("养护班组长"),
};
const pages = {};
const size = 20;
const workTypes = {PRUNE: "修剪", WEED: "除草", FERTILIZE: "施肥", REPLANT: "补植", CLEAN: "清洁", COLD_PROTECTION: "防寒"};
const orders = {PENDING_DISPATCH: "待派单", DISPATCHED: "已派单", IN_PROGRESS: "作业中",
  COMPLETED: "已完工", ACCEPTED: "验收通过", VOID: "已作废"};
const decisions = {APPROVED: "通过", REJECTED: "驳回"};
const reviews = {PENDING: "待审核", APPROVED: "已通过", REJECTED: "已驳回"};
const severity = {LIGHT: "轻度", MEDIUM: "中度", HEAVY: "重度"};
const facilityTypes = {SPRINKLER: "喷灌", DRIP: "滴灌", INTAKE: "取水", RESERVOIR: "蓄水", PUMP: "泵站"};
const waterSources = {TAP: "自来水", RECLAIMED: "再生水", RAIN: "雨水"};
const targets = {GREEN_SPACE: "绿地", ANCIENT_TREE: "古树", FACILITY: "设施"};
const cycles = {QUARTER: "按季", YEAR: "按年"};
const feedbackTypes = {FACILITY: "设施", PEST: "病虫害", SANITATION: "卫生", OTHER: "其他"};
const feedbackStates = {PENDING: "待派发", PROCESSING: "处理中", CLOSED: "已办结"};

function node(tag, text, attributes = {}) {
  const result = document.createElement(tag);
  if (text !== null) result.textContent = text;
  for (const [key, value] of Object.entries(attributes)) result.setAttribute(key, value);
  return result;
}

function note(text) {
  return node("p", text, {class: "workspace-note"});
}

function feedback(text, error = false) {
  statusLine.textContent = text;
  statusLine.toggleAttribute("data-error", error);
}

async function api(path, data, write = false) {
  const headers = {Accept: "application/json"};
  const options = {headers, cache: "no-store"};
  if (write) {
    options.method = "POST";
    headers["X-CSRF-Token"] = config.csrf;
    if (data instanceof FormData) options.body = data;
    else if (data !== undefined) {
      headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(data);
    }
  }
  const response = await fetch("/api/v1" + path, options);
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(result.message || "请求失败，请刷新页面后重试。");
    error.status = response.status;
    throw error;
  }
  return result;
}

function timestamp(offset = 0) {
  return new Date(Date.now() + 8 * 3600000 + offset).toISOString().slice(0, 23);
}

function showTime(value) {
  return value ? new Intl.DateTimeFormat("zh-CN", {dateStyle: "short", timeStyle: "medium",
    timeZone: "Asia/Shanghai"}).format(new Date(value)) : "—";
}

function dateTime(name, label, value = timestamp()) {
  return {name, label: label + "（北京时间）", type: "datetime-local", step: ".001", value};
}

function dropdown(name, label, options, settings = {}) {
  return {name, label, options: Object.entries(options), ...settings};
}

function field(spec) {
  const label = node("label", spec.label);
  let control;
  if (spec.options) {
    control = node("select", null);
    if (!spec.value || spec.optional) control.append(node("option", spec.placeholder || "请选择", {value: ""}));
    for (const [value, text] of spec.options) control.append(node("option", text, {value}));
  } else {
    control = node(spec.type === "textarea" ? "textarea" : "input", null);
    if (spec.type && spec.type !== "textarea") control.type = spec.type;
    for (const name of ["min", "max", "step", "maxlength", "accept", "pattern", "placeholder"]) {
      if (spec[name] !== undefined) control.setAttribute(name, spec[name]);
    }
  }
  control.name = spec.name;
  control.required = !spec.optional;
  if (spec.value !== undefined) control.value = spec.value;
  label.append(control);
  return label;
}

function valueOf(control) {
  if (control.type === "datetime-local") {
    const value = control.value.length === 16 ? control.value + ":00" : control.value;
    return new Date(value + "+08:00").toISOString();
  }
  return control.dataset.integer === "true" ? Number(control.value) : control.value.trim();
}

function section(title, ...children) {
  const panel = node("section", null, {class: "workspace-panel"});
  panel.append(node("h2", title), ...children);
  return panel;
}

function card(id, title, ...children) {
  const article = node("article", null, {class: "workspace-panel", "data-record": id});
  article.append(node("h3", title), ...children);
  return article;
}

function details(title, ...children) {
  const element = node("details", null);
  element.append(node("summary", title), ...children);
  return element;
}

function actions(...children) {
  const element = node("div", null, {class: "workspace-actions"});
  element.append(...children);
  return element;
}

async function run(control, callback, message) {
  control.disabled = true;
  feedback("正在提交…");
  try {
    await callback();
    feedback(message + "成功。");
    await render();
  } catch (error) {
    feedback(error.message, true);
  } finally {
    control.disabled = false;
  }
}

function button(title, path) {
  const element = node("button", title, {type: "button"});
  element.addEventListener("click", () => run(element, () => api(path, undefined, true), title));
  return element;
}

function form(title, path, specs, prepare = (data) => data) {
  const element = node("form", null, {class: "workspace-form", "aria-label": title});
  for (const spec of specs) {
    const label = field(spec);
    if (spec.integer) label.lastChild.dataset.integer = "true";
    element.append(label);
  }
  const submit = node("button", title, {type: "submit"});
  element.append(submit);
  element.addEventListener("submit", (event) => {
    event.preventDefault();
    void run(submit, async () => {
      const data = {};
      for (const spec of specs) {
        const control = element.elements.namedItem(spec.name);
        if (!control.disabled && control.value && control.type !== "file") data[spec.name] = valueOf(control);
      }
      return api(path, await prepare(data, element), true);
    }, title);
  });
  return element;
}

function withPhoto(context, orderId) {
  let previousFile;
  let attachmentId;
  return async (data, element) => {
    const file = element.elements.photo.files[0];
    if (file && file !== previousFile) {
      const upload = new FormData();
      upload.set("file", file);
      upload.set("context", context);
      if (orderId) upload.set("workOrderId", orderId);
      attachmentId = (await api("/attachments", upload, true)).attachmentId;
      previousFile = file;
    }
    return file ? {...data, attachmentId} : data;
  };
}

const photoField = {name: "photo", label: "现场照片（可选，JPEG 或 PNG）", type: "file",
  accept: "image/jpeg,image/png", optional: true};

function photoLink(id) {
  return node("a", "查看现场照片", {href: "/api/v1/attachments/" + encodeURIComponent(id), target: "_blank", rel: "noopener"});
}

function pathPage(path, page, limit) {
  const params = new URLSearchParams({page, size: limit});
  return path + (path.includes("?") ? "&" : "?") + params;
}

async function options(path, key, label) {
  const all = {};
  for (let page = 1; ; page++) {
    const {items} = await api(pathPage(path, page, 100));
    for (const item of items) all[item[key]] = typeof label === "function" ? label(item) : item[label];
    if (items.length < 100) return all;
  }
}

async function list(title, path, key, display) {
  const page = pages[key] || 1;
  const {items} = await api(pathPage(path, page, size));
  const panel = section(title);
  if (!items.length) panel.append(note("本页暂无记录。"));
  else panel.append(...await Promise.all(items.map(display)));
  const nav = actions();
  for (const [label, next, visible] of [["上一页", page - 1, page > 1], ["下一页", page + 1, items.length === size]]) {
    if (!visible) continue;
    const control = node("button", label, {type: "button"});
    control.addEventListener("click", () => {
      pages[key] = next;
      void render();
    });
    nav.append(control);
  }
  if (nav.childElementCount) panel.append(note("第 " + page + " 页"), nav);
  return panel;
}

const greenOptions = async () => Object.fromEntries((await api("/operations/green-space-options")).items
  .map((item) => [item.greenSpaceId, item.name]));
const teamOptions = () => options("/dictionaries/maintenance-teams", "id", "teamName");
const decimal = (name, label, digits, value, optional = false) =>
  ({name, label, type: "number", min: "0", step: digits, value, optional});
const textField = (name, label, maxlength, optional = false) => ({name, label, maxlength, optional});
const description = (name, label) => ({name, label, type: "textarea", maxlength: "16000"});

function workForm(path, order, materials) {
  const attach = withPhoto("work_log", order.workOrderId);
  const rows = node("div", null, {class: "workspace-rows"});
  const add = node("button", "添加物料领用", {type: "button"});
  add.addEventListener("click", () => {
    if (rows.childElementCount === 101) return;
    const row = node("div", null, {class: "workspace-form"});
    const specs = [dropdown("materialId", "物料", materials), {...decimal("quantity", "数量", ".0001"), min: ".0001"},
      decimal("unitPrice", "单价（元）", ".0001")];
    const remove = node("button", "移除此条", {type: "button"});
    remove.addEventListener("click", () => row.remove());
    row.append(...specs.map(field), remove);
    rows.insertBefore(row, add);
  });
  rows.append(add);
  const element = form("保存作业", path + "/work-logs", [
    dateTime("startedAt", "开始时间"), dateTime("endedAt", "结束时间"),
    decimal("laborHours", "工时（小时）", ".01", "1"), textField("weatherCondition", "天气（可选）", 80, true),
    description("workDescription", "作业内容"), photoField,
  ], (data, formElement) => attach({...data, materials: [...rows.querySelectorAll(".workspace-form")].map((row) =>
    Object.fromEntries([...row.querySelectorAll("select, input")].map((input) => [input.name, input.value])))}, formElement));
  if (Object.keys(materials).length) element.insertBefore(rows, element.lastChild);
  return element;
}

async function orderWorkspace() {
  const [greens, teams, materials] = await Promise.all([
    roles.agency ? greenOptions() : {}, roles.agency ? teamOptions() : {},
    roles.crew ? options("/dictionaries/materials", "id", (row) => row.materialName + "（" + row.stockUnit + "）") : {},
  ]);
  if (roles.agency) content.append(section("创建临时工单", form("创建工单", "/work-orders", [
    dropdown("greenSpaceId", "绿地", greens), dropdown("maintenanceTeamId", "承接班组", teams),
    dropdown("workType", "作业类型", workTypes, {value: "PRUNE"}), dateTime("dueAt", "截止时间", timestamp(3600000)),
  ])));
  content.append(await list("工单列表", "/work-orders", "orders", async (order) => {
    const id = order.workOrderId;
    const path = "/work-orders/" + id;
    const own = roles.crew && config.crewId === order.maintenanceTeamId;
    const state = order.orderStatus;
    const currentStatus = order.acceptanceResult === "FAIL" ? "验收不通过" :
      state === "COMPLETED" && order.inspectionSubmittedAt ? "待验收" : orders[state];
    const panel = card(id, "工单 " + id + " · " + currentStatus,
      note((greens[order.greenSpaceId] || "绿地 " + order.greenSpaceId) + " · " + workTypes[order.workType]
        + " · " + (teams[order.maintenanceTeamId] || "班组 " + order.maintenanceTeamId) + " · 截止 " + showTime(order.dueAt)));
    if (roles.agency && state === "PENDING_DISPATCH") panel.append(actions(button("派发工单", path + "/dispatch")));
    if (own && state === "DISPATCHED") panel.append(actions(button("接单", path + "/accept-assignment")));
    if (state === "IN_PROGRESS" || state === "COMPLETED" || state === "ACCEPTED") {
      const {items} = await api(path + "/work-logs");
      const entries = items.map((log) => {
        const entry = node("div", null);
        entry.append(note(log.workDescription + " · " + log.laborHours + " 小时"));
        if (log.attachmentId) entry.append(photoLink(log.attachmentId));
        else if (own && !order.inspectionSubmittedAt && state !== "ACCEPTED") {
          entry.append(form("补传现场照片", path + "/work-logs/" + log.workLogId + "/photo",
            [{...photoField, label: "现场照片", optional: false}], withPhoto("work_log", id)));
        }
        return entry;
      });
      if (entries.length) panel.append(details("查看作业记录（" + entries.length + "）", ...entries));
      if (own && state === "IN_PROGRESS") {
        panel.append(details("登记作业", note("保存作业时可先不上传照片。提交验收前须绑定至少一张。"),
          workForm(path, order, materials)));
        if (items.length) panel.append(actions(button("登记完工", path + "/complete")));
      }
      if (own && state === "COMPLETED" && !order.inspectionSubmittedAt) {
        if (items.some((item) => item.attachmentId)) panel.append(actions(button("提交验收", path + "/submit-for-inspection")));
        else panel.append(note("请先在作业记录下补传现场照片。"));
      }
      if (roles.agency && order.inspectionSubmittedAt && !order.acceptanceResult) {
        panel.append(form("保存验收结果", path + "/inspection", [
          dropdown("acceptanceResult", "验收结论", {PASS: "验收通过", FAIL: "验收不通过"}),
        ]));
      }
      if (roles.agency && order.acceptanceResult === "FAIL") {
        panel.append(details("发起返工", form("创建返工单", path + "/reworks", [
          dateTime("dueAt", "新截止时间", timestamp(3600000)),
          dropdown("maintenanceTeamId", "承接班组（可选）", teams, {optional: true, placeholder: "沿用原班组"}),
        ])));
      }
    }
    return panel;
  }));
}

async function pestWorkspace() {
  const [greens, plants, pests] = await Promise.all([greenOptions(),
    options("/dictionaries/plant-species", "id", "speciesName"), options("/dictionaries/pest-species", "id", "chineseName")]);
  content.append(section("上报植保监测", note("发生面积和受害株数至少填写一项。"), form("提交监测", "/pest-monitoring", [
    dropdown("greenSpaceId", "绿地", greens), dropdown("plantSpeciesId", "植物", plants), dropdown("pestSpeciesId", "病虫害", pests),
    dropdown("severity", "受害程度", severity, {value: "LIGHT"}), dateTime("observedAt", "监测时间"),
    decimal("affectedAreaM2", "发生面积（平方米，可选）", ".01", undefined, true),
    {...decimal("affectedPlantCount", "受害株数（可选）", "1", undefined, true), integer: true}, photoField,
  ], withPhoto("pest_monitoring"))));
  content.append(await list("监测与审核", "/pest-monitoring", "pest", (record) => {
    const id = record.pestMonitoringId;
    const panel = card(id, "监测 " + id + " · " + reviews[record.reviewStatus],
      note((greens[record.greenSpaceId] || record.greenSpaceId) + " · " + (pests[record.pestSpeciesId] || record.pestSpeciesId)
        + " · " + severity[record.severity] + " · " + showTime(record.observedAt)),
      note("植物 " + (plants[record.plantSpeciesId] || record.plantSpeciesId) + " · 面积 " + (record.affectedAreaM2 ?? "—")
        + " ㎡ · 受害 " + (record.affectedPlantCount ?? "—") + " 株 · " + (record.alert?.matchedRules?.length ? "命中预警" : "无预警")));
    if (record.attachmentId) panel.append(photoLink(record.attachmentId));
    if (record.reviewStatus === "PENDING") {
      if (record.observerUserAccountId === config.accountId) panel.append(note("本人上报，请由另一名植保技术员审核。"));
      else panel.append(form("提交审核", "/pest-monitoring/" + id + "/review", [dropdown("reviewStatus", "审核结论", decisions)]));
    }
    return panel;
  }));
}

async function irrigationWorkspace() {
  const greens = await greenOptions();
  const facilities = await options("/irrigation-facilities", "irrigationFacilityId", (record) =>
    (greens[record.greenSpaceId] || "绿地 " + record.greenSpaceId) + " · " + facilityTypes[record.facilityType] + " " + record.irrigationFacilityId);
  const selectFacility = () => dropdown("irrigationFacilityId", "灌溉设施", facilities);
  function logForm(record) {
    const specs = [dateTime("startedAt", "实际开始"), dateTime("endedAt", "实际结束"),
      {...textField("irrigationMethod", "灌溉方式", 24), value: "滴灌"},
      dropdown("waterSourceType", "水源", waterSources, {value: "RECLAIMED"}),
      decimal("waterVolumeM3", "用水量（立方米）", ".0001", "1")];
    if (!record) specs.unshift(selectFacility());
    return form("保存灌溉记录", "/irrigation-logs", specs, (data) => record ?
      {...data, irrigationFacilityId: record.irrigationFacilityId, irrigationSuggestionId: record.irrigationSuggestionId} : data);
  }
  content.append(section("设施和灌溉建议", details("登记新设施", form("保存设施", "/irrigation-facilities", [
    dropdown("greenSpaceId", "绿地", greens), dropdown("facilityType", "设施类型", facilityTypes, {value: "DRIP"}),
    decimal("coverageAreaM2", "覆盖面积（平方米）", ".01", "100"), dateTime("commissionedAt", "启用时间"),
  ])), form("生成灌溉建议", "/irrigation-suggestions", [
    selectFacility(), {...decimal("soilMoisturePct", "土壤含水率（%）", ".01", "25"), max: "100"},
    decimal("forecastRainMm", "未来 24 小时预报降雨（毫米）", ".01", "0"),
    dropdown("inputSource", "输入来源", {MANUAL: "人工录入", SYNTHETIC: "演示数据"}, {value: "MANUAL"}),
  ])));
  content.append(await list("灌溉建议", "/irrigation-suggestions", "suggestions", async (record) => {
    const id = record.irrigationSuggestionId;
    const recommendation = record.shouldIrrigate === null ? "历史建议" : record.shouldIrrigate ? "建议灌溉" : "建议暂缓";
    const panel = card(id, "建议 " + id + " · " + recommendation,
      note((facilities[record.irrigationFacilityId] || record.irrigationFacilityId) + " · " +
        (record.confirmedAt ? "已确认 " + showTime(record.confirmedAt) : "待确认")),
      note([record.soilMoistureSummary, record.weatherForecastSummary].filter(Boolean).join(" · ")));
    if (!record.confirmedAt) panel.append(actions(button("确认建议", "/irrigation-suggestions/" + id + "/confirm")));
    else if (record.isExecuted) panel.append(note("已登记实际灌溉"));
    else if (record.shouldIrrigate) {
      panel.append(details("按此建议登记实际灌溉", logForm(record)));
    }
    return panel;
  }));
  content.append(section("直接补登实际灌溉", logForm(null)));
  content.append(await list("实际用水记录", "/irrigation-logs", "water", (record) => card(record.irrigationLogId,
    "灌溉 " + record.irrigationLogId + " · " + record.waterVolumeM3 + " m³",
    note((facilities[record.irrigationFacilityId] || record.irrigationFacilityId) + " · " + waterSources[record.waterSourceType]
      + " · " + record.irrigationMethod + " · " + showTime(record.startedAt)
      + (record.irrigationSuggestionId ? " · 建议 " + record.irrigationSuggestionId : "")))));
}
const fulfillmentMethods = {MONEY: "资金", GOODS: "物资", VOLUNTEER: "志愿服务"};

async function adoptionWorkspace() {
  const [greens, ...candidateResults] = await Promise.all([greenOptions(), ...Object.keys(targets).map((type) =>
    api("/admin/adoption-target-options?targetType=" + type))]);
  const candidates = Object.fromEntries(Object.keys(targets).map((type, index) => [type, candidateResults[index].items]));
  const registration = form("登记认养对象", "/admin/adoption-targets", [
    dropdown("targetType", "对象类型", targets, {value: "GREEN_SPACE"}),
    dropdown("targetId", "待认养对象", {}),
  ]);
  const inputs = registration.elements;
  function setTarget() {
    const items = candidates[inputs.targetType.value];
    inputs.targetId.replaceChildren(node("option", items.length ? "请选择对象" : "暂无可登记对象", {value: ""}),
      ...items.map((item) => node("option", item.displayName + " · 编号 " + item.targetId, {value: item.targetId})));
    registration.querySelector('button[type="submit"]').disabled = !items.length;
  }
  inputs.targetType.addEventListener("change", setTarget);
  setTarget();
  const publicLink = node("a", "查看对外协议公示", {href: "/public/adoption-agreements"});
  content.append(section("认养对象", registration, publicLink));
  content.append(await list("认养申请", "/admin/adoption-applications", "adoption", async (application) => {
    const id = application.adoptionApplicationId;
    const path = "/adoption-applications/" + id;
    const targetName = application.targetType === "GREEN_SPACE" ? greens[application.targetId] : "";
    const panel = card(id, "申请 " + id + " · " + reviews[application.reviewStatus],
      note(application.applicantName + " · " + (targetName || targets[application.targetType] + " " + application.targetId)
        + " · " + application.requestedTermYears + " 年 · 申请金额 " + application.requestedAmount + " 元"));
    if (application.reviewStatus === "PENDING") {
      panel.append(form("审核认养申请", path + "/review", [dropdown("reviewStatus", "审核结论", decisions)]));
    }
    if (application.reviewStatus === "APPROVED") {
      const agreement = await api(path + "/agreement").catch((error) => {
        if (error.status !== 404) throw error;
        return null;
      });
      if (!agreement) {
        panel.append(details("签订协议", form("保存认养协议", path + "/agreement", [
          {name: "effectiveStartDate", label: "生效起始日", type: "date", value: timestamp().slice(0, 10)},
          {name: "effectiveEndDate", label: "协议结束日", type: "date"},
          dropdown("fulfillmentCycle", "履约周期", cycles, {value: "QUARTER"}),
          decimal("agreedAmount", "协议金额（可选，默认沿用申请金额）", ".01", undefined, true),
        ])));
      } else {
        const agreementPath = "/adoption-agreements/" + agreement.adoptionAgreementId;
        panel.append(note("协议 " + agreement.adoptionAgreementId + " · " + agreement.effectiveStartDate + " 至 "
          + agreement.effectiveEndDate + " · " + cycles[agreement.fulfillmentCycle]
          + " · " + (agreement.publicationStatus === "PUBLISHED" ? "已公示" : "未公示")));
        if (agreement.publicationStatus !== "PUBLISHED") panel.append(actions(button("公示协议", agreementPath + "/publish")));
        const {items} = await api(agreementPath + "/fulfillments");
        panel.append(details("登记与查看履约（" + items.length + "）",
          ...items.map((row) => note("第 " + row.cycleNumber + " 期 · " + fulfillmentMethods[row.fulfillmentMethod]
            + " · " + row.fulfillmentDetails + " · " + showTime(row.fulfilledAt))),
          form("保存履约记录", agreementPath + "/fulfillments", [
            dateTime("fulfilledAt", "履约时间"), dropdown("fulfillmentMethod", "履约方式", fulfillmentMethods),
            description("fulfillmentDetails", "履约内容"),
          ])));
      }
    }
    return panel;
  }));
}

async function feedbackWorkspace() {
  const units = await options("/dictionaries/maintenance-units", "id", "unitName");
  const {items} = await api("/admin/feedback");
  const panel = section("反馈列表");
  if (!items.length) panel.append(note("暂无反馈。"));
  for (const item of items) {
    const id = item.publicFeedbackId;
    const path = "/feedback/" + id;
    const entry = card(id, "反馈 " + id + " · " + feedbackStates[item.handlingStatus],
      note(feedbackTypes[item.feedbackType] + " · " + item.locationDescription + " · " + showTime(item.submittedAt)));
    const ticket = details("查看并办理");
    ticket.addEventListener("toggle", async () => {
      if (!ticket.open || ticket.dataset.loaded) return;
      ticket.dataset.loaded = "true";
      ticket.setAttribute("aria-busy", "true");
      try {
        const record = await api(path);
        const logs = record.handlingLogs || [];
        ticket.append(note("当前责任单位：" + (record.responsibleUnitName || "待派发")));
        if (record.attachmentId) ticket.append(photoLink(record.attachmentId));
        for (const log of logs) {
          ticket.append(note((log.responsibleUnitName || "处理记录") + " · " + showTime(log.handledAt) + " · " + log.handlingDetails));
        }
        if (record.handlingStatus === "CLOSED") {
          ticket.append(note("处理回复：" + record.replyText));
        } else {
          const unit = {...textField("responsibleUnitName", "责任单位", 120), value: record.responsibleUnitName || ""};
          const assignment = form("派发反馈", path + "/assignments", [unit]);
          const suggestionId = "responsible-units-" + id;
          assignment.elements.responsibleUnitName.setAttribute("list", suggestionId);
          const unitsList = node("datalist", null, {id: suggestionId});
          unitsList.append(...Object.values(units).map((name) => node("option", null, {value: name})));
          assignment.append(unitsList);
          ticket.append(assignment);
          if (record.responsibleUnitName) ticket.append(form("保存处理记录", path + "/handling-logs", [
            dateTime("handledAt", "处理时间"), description("handlingDetails", "处置内容"),
          ]));
          if (logs.length) ticket.append(form("回复并办结", path + "/close", [description("replyText", "回复内容")]));
          else ticket.append(note("登记处理记录后可回复并办结。"));
        }
      } catch (error) {
        delete ticket.dataset.loaded;
        feedback(error.message, true);
      } finally {
        ticket.removeAttribute("aria-busy");
      }
    });
    entry.append(ticket);
    panel.append(entry);
  }
  content.append(panel);
}

async function accountsWorkspace() {
  const [{items: accounts}, {items: accountRoles}, teams] = await Promise.all([
    api("/admin/accounts"), api("/dictionaries/roles"), teamOptions(),
  ]);
  const staff = Object.fromEntries(accountRoles.filter((item) => item.roleName !== "公众用户").map((item) => [item.id, item.roleName]));
  const create = form("开通后台账号", "/admin/accounts", [
    textField("username", "登录名", 64), {name: "password", label: "初始密码", type: "password", maxlength: 1024},
    dropdown("roleId", "角色", staff), dropdown("maintenanceTeamId", "班组", teams, {optional: true}),
  ], ({roleId, ...data}) => ({...data, roleIds: [roleId]}));
  const role = create.elements.roleId;
  const team = create.elements.maintenanceTeamId;
  function setTeam() {
    const forCrew = staff[role.value] === "养护班组长";
    team.required = forCrew;
    team.disabled = !forCrew;
    team.parentElement.hidden = !forCrew;
  }
  role.addEventListener("change", setTeam);
  setTeam();
  content.append(section("开通账号", create), section("系统角色", note(accountRoles.map((item) => item.roleName).join("、"))),
    section("账号列表", ...accounts.map((account) => card(account.userAccountId, account.username,
      note(account.isEnabled ? "启用" : "停用")))));
}

async function render() {
  content.setAttribute("aria-busy", "true");
  content.replaceChildren();
  try {
    const workspaces = {accounts: accountsWorkspace, orders: orderWorkspace, pest: pestWorkspace,
      irrigation: irrigationWorkspace, adoption: adoptionWorkspace, feedback: feedbackWorkspace};
    await workspaces[config.workspace]();
  } catch (error) {
    feedback(error.message, true);
  } finally {
    content.setAttribute("aria-busy", "false");
  }
}

void render();
