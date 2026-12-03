import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {once} from "node:events";
import {readFile} from "node:fs/promises";
import {join} from "node:path";
import {setTimeout as pause} from "node:timers/promises";

const [chrome, profile, origin, password, photo] = process.argv.slice(2);
const browser = spawn(chrome, ["--headless=new", "--user-data-dir=" + profile, "--remote-debugging-port=0",
  "--no-first-run", "--disable-background-networking", "about:blank"], {windowsHide: true, stdio: "ignore"});
let socket;
const pending = new Map();
let nextId = 0;

async function until(callback) {
  for (let attempt = 0; attempt < 100; attempt++) {
    try {
      const result = await callback();
      if (result) return result;
    } catch (error) {
      if (!["ENOENT", "ECONNREFUSED"].includes(error.code)
          && !/execution context|target navigated|cannot find context/i.test(error.message)) throw error;
    }
    await pause(100);
  }
  throw new Error("Browser step timed out.");
}

function command(method, params = {}) {
  const id = ++nextId;
  return new Promise((accept, reject) => {
    pending.set(id, {accept, reject});
    socket.send(JSON.stringify({id, method, params}));
  });
}

async function evaluate(expression) {
  const value = await command("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true});
  if (value.exceptionDetails) throw new Error(value.exceptionDetails.exception?.description || value.exceptionDetails.text);
  return value.result.value;
}

async function visit(path, selector) {
  await command("Page.navigate", {url: origin + path});
  await until(() => evaluate(`location.pathname === ${JSON.stringify(path.split("?")[0])} &&
    document.readyState === "complete" && Boolean(document.querySelector(${JSON.stringify(selector)}))`));
}

async function signIn(username) {
  await visit("/auth/login", 'input[name="username"]');
  await evaluate(`document.querySelector('[name=username]').value = ${JSON.stringify(username)};
    document.querySelector('[name=password]').value = ${JSON.stringify(password)};
    document.querySelector('form').requestSubmit(); true`);
  await until(() => evaluate("location.pathname === '/' && Boolean(document.querySelector('form[action$=logout]'))"));
}

async function signOut() {
  await visit("/", "form[action$=logout]");
  await evaluate("document.querySelector('form[action$=logout]').requestSubmit(); true");
  await until(() => evaluate("location.pathname === '/' && !document.querySelector('form[action$=logout]')"));
}

async function workspace(name) {
  await visit("/operations/" + name, "#workspace-content");
  await until(() => evaluate('document.querySelector("#workspace-content").getAttribute("aria-busy") === "false"'));
  assert.equal(await evaluate('document.querySelector("#workspace-status").hasAttribute("data-error")'), false,
    await evaluate('document.querySelector("#workspace-status").textContent'));
}

async function waitText(selector, expected) {
  await until(() => evaluate("document.querySelector(" + JSON.stringify(selector) + ")?.textContent.includes("
    + JSON.stringify(expected) + ")"));
}

async function fill(selector, values) {
  await evaluate(`(() => {
    const form = document.querySelector(${JSON.stringify(selector)});
    for (const [key, value] of Object.entries(${JSON.stringify(values)})) {
      const input = form.elements.namedItem(key);
      if (!input) throw new Error("Missing form control: " + key);
      input.value = value;
      input.dispatchEvent(new Event("change", {bubbles: true}));
      if (input.value !== value && input.type !== "datetime-local") throw new Error("Cannot select: " + key + "=" + value);
    }
    return true;
  })()`);
}

async function submit(selector, values = {}, expectNavigation = false) {
  await fill(selector, values);
  const errors = await evaluate(`(() => {
    const form = document.querySelector(${JSON.stringify(selector)});
    if (!form.reportValidity()) return [...form.querySelectorAll(":invalid")].map(input => input.name + "=" + input.value + " " + input.validationMessage);
    form.querySelector('button[type=submit]').click();
    return [];
  })()`);
  assert.deepEqual(errors, [], "Invalid form " + selector);
  if (!expectNavigation) await saved(selector);
}

async function saved(action) {
  const status = await until(() => evaluate(`(() => {
    const result = document.querySelector("#workspace-status");
    return document.querySelector("#workspace-content").getAttribute("aria-busy") === "false" &&
      (result.hasAttribute("data-error") || result.textContent.endsWith("成功。")) && result.textContent;
  })()`));
  assert.ok(status.endsWith("成功。"), action + ": " + status);
}

async function clickAction(parent, label) {
  await evaluate(`(() => {
    const button = [...document.querySelectorAll(${JSON.stringify(parent + " button")})]
      .find(item => item.textContent === ${JSON.stringify(label)});
    if (!button) throw new Error("Missing button: " + ${JSON.stringify(label)});
    button.click();
    return true;
  })()`);
  await saved(label);
}

async function openDetails(parent, label) {
  await evaluate(`(() => {
    const summary = Array.from(document.querySelectorAll(${JSON.stringify(parent + " summary")}))
      .find(item => item.textContent.startsWith(${JSON.stringify(label)}));
    if (!summary) throw new Error("Missing details: " + ${JSON.stringify(label)});
    summary.click();
    return true;
  })()`);
}

async function record(title) {
  const id = await until(() => evaluate(`Array.from(document.querySelectorAll("article[data-record]"))
    .find(item => item.querySelector("h3").textContent.includes(${JSON.stringify(title)}))?.dataset.record`));
  return 'article[data-record="' + id + '"]';
}

function namedForm(name, parent = "") {
  return parent + ' form[aria-label="' + name + '"]';
}

async function setFile(selector) {
  const {root} = await command("DOM.getDocument");
  const {nodeId} = await command("DOM.querySelector", {nodeId: root.nodeId, selector});
  assert.ok(nodeId, "Missing file input");
  await command("DOM.setFileInputFiles", {nodeId, files: [photo]});
}

function chinaDateTime(offset = 0) {
  return new Date(Date.now() + 8 * 3600000 + offset).toISOString().slice(0, 23);
}

async function rejection(path, status) {
  assert.equal(await evaluate(`fetch(${JSON.stringify(path)}, {cache: "no-store"}).then(response => response.status)`), status);
}

try {
  const port = (await until(() => readFile(join(profile, "DevToolsActivePort"), "utf8"))).split(/\r?\n/)[0];
  const response = await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, {method: "PUT"});
  const target = await response.json();
  socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((accept, reject) => {
    socket.addEventListener("open", accept, {once: true});
    socket.addEventListener("error", reject, {once: true});
  });
  socket.addEventListener("message", (event) => {
    const item = JSON.parse(event.data);
    const callback = pending.get(item.id);
    if (!callback) return;
    pending.delete(item.id);
    if (item.error) callback.reject(new Error(item.error.message));
    else callback.accept(item.result);
  });
  await signIn("demo_admin");
  await workspace("accounts");
  await waitText("#workspace-content", "公众用户");
  const reviewerRole = await evaluate('Array.from(document.querySelector("[name=roleId]").options).find(item => item.textContent === "植保技术员").value');
  await submit(namedForm("开通后台账号"), {username: "browser_reviewer", password, roleId: reviewerRole});
  await waitText("#workspace-content", "browser_reviewer");
  await rejection("/operations/orders", 403);
  console.log("PASS 系统管理员：查看七种角色并开通植保审核账号。");
  await signOut();

  await signIn("demo_resource");
  await visit("/green-spaces/new", "form");
  await submit("main form", {name: "浏览器联动绿地", areaM2: "1200", centerLongitude: "116.100010",
    centerLatitude: "40.100010", establishedYear: "2020", maintenanceGrade: "FIRST", maintenanceUnitId: "1"}, true);
  await until(() => evaluate('location.pathname.startsWith("/green-spaces/") && location.pathname !== "/green-spaces/new"'));
  await waitText("h1", "浏览器联动绿地");
  const greenId = await evaluate("location.pathname.split('/').at(-1)");
  console.log("PASS 绿地资源管理员：新建并查看五线共享绿地。");
  await signOut();

  await signIn("demo_institution");
  await workspace("orders");
  await submit(namedForm("创建工单"), {greenSpaceId: greenId, maintenanceTeamId: "1"});
  const order = await record("待派单");
  await clickAction(order, "派发工单");
  await waitText(order + " h3", "已派单");
  await workspace("adoption");
  await submit(namedForm("登记认养对象"), {targetId: greenId});
  await signOut();

  await signIn("demo_crew");
  await workspace("orders");
  await clickAction(order, "接单");
  await waitText(order + " h3", "作业中");
  await openDetails(order, "登记作业");
  const work = namedForm("保存作业", order);
  const workTime = chinaDateTime();
  await submit(work, {startedAt: workTime, endedAt: workTime, workDescription: "演示修剪作业"});
  await clickAction(order, "登记完工");
  await waitText(order, "补传现场照片");
  assert.equal(await evaluate("Array.from(document.querySelectorAll(" + JSON.stringify(order + " button") +
    ")).some(button => button.textContent === '提交验收')"), false);
  await openDetails(order, "查看作业记录");
  const photoForm = namedForm("补传现场照片", order);
  await setFile(photoForm + ' input[type="file"]');
  await submit(photoForm);
  await clickAction(order, "提交验收");
  await waitText(order + " h3", "待验收");
  await rejection("/operations/adoption", 403);
  console.log("PASS 养护班组长：接单、保存作业、完工、补传照片并提交验收。");
  await signOut();

  await signIn("demo_pest");
  await workspace("pest");
  await submit(namedForm("提交监测"), {greenSpaceId: greenId, plantSpeciesId: "1", pestSpeciesId: "1", affectedPlantCount: "5"});
  const observation = await record("待审核");
  await waitText(observation, "本人上报");
  assert.equal(await evaluate("Boolean(document.querySelector(" + JSON.stringify(namedForm("提交审核", observation)) + "))"), false);
  await signOut();
  await signIn("browser_reviewer");
  await workspace("pest");
  await submit(namedForm("提交审核", observation), {reviewStatus: "APPROVED"});
  await waitText(observation + " h3", "已通过");
  console.log("PASS 植保技术员：上报人无自审操作，第二名技术员审核通过。");
  await signOut();

  await signIn("demo_facility");
  await workspace("irrigation");
  await openDetails("#workspace-content", "登记新设施");
  await submit(namedForm("保存设施"), {greenSpaceId: greenId});
  const facilityId = await evaluate('Array.from(document.querySelector("[name=irrigationFacilityId]").options)'
    + '.find(item => item.textContent.includes("浏览器联动绿地")).value');
  await submit(namedForm("生成灌溉建议"), {irrigationFacilityId: facilityId, inputSource: "SYNTHETIC"});
  const suggestion = await record("建议灌溉");
  await clickAction(suggestion, "确认建议");
  await openDetails(suggestion, "按此建议登记实际灌溉");
  const irrigationTime = chinaDateTime();
  await submit(namedForm("保存灌溉记录", suggestion), {startedAt: irrigationTime, endedAt: irrigationTime, waterVolumeM3: "3.25"});
  await waitText("#workspace-content", "3.2500 m³");
  await waitText(suggestion, "已登记实际灌溉");
  console.log("PASS 设施运维人员：建档、生成并确认建议、关联登记 3.25 m³ 再生水。");
  await signOut();

  await signIn("demo_public");
  await visit("/public/adoption-projects", "li a");
  const applicationPage = await evaluate('Array.from(document.querySelectorAll("li")).find(item => '
    + 'item.textContent.includes("浏览器联动绿地")).querySelector("a").getAttribute("href")');
  await visit(applicationPage, 'input[name="applicantName"]');
  await submit("main form", {applicantName: "合成认养申请人", contactInfo: "synthetic-contact",
    requestedTermYears: "1", requestedAmount: "5"}, true);
  await until(() => evaluate('location.pathname.startsWith("/adoption-applications/") && document.body.textContent.includes("待审")'));
  const applicationDetail = await evaluate("location.pathname");
  await visit("/feedback/new", 'input[name="reporterName"]');
  await submit("main form", {reporterName: "合成反馈人", contactInfo: "synthetic-contact",
    locationDescription: "浏览器联动绿地北门巡检口"}, true);
  await until(() => evaluate('location.pathname.startsWith("/feedback/") && document.body.textContent.includes("待处理")'));
  const feedbackDetail = await evaluate("location.pathname");
  await rejection("/operations/feedback", 403);
  await rejection("/api/v1/operations/green-space-options", 403);
  await signOut();

  await signIn("demo_institution");
  await workspace("orders");
  await openDetails(order, "查看作业记录");
  await waitText(order + ' a[href^="/api/v1/attachments/"]', "查看现场照片");
  await submit(namedForm("保存验收结果", order), {acceptanceResult: "PASS"});
  await waitText(order + " h3", "验收通过");
  await workspace("adoption");
  const application = await record("待审核");
  await submit(namedForm("审核认养申请", application), {reviewStatus: "APPROVED"});
  await openDetails(application, "签订协议");
  await submit(namedForm("保存认养协议", application), {effectiveEndDate: chinaDateTime(90 * 86400000).slice(0, 10)});
  await clickAction(application, "公示协议");
  await waitText(application, "已公示");
  await openDetails(application, "登记与查看履约");
  await submit(namedForm("保存履约记录", application), {fulfillmentMethod: "MONEY", fulfillmentDetails: "合成演示款记录"});
  await waitText(application, "合成演示款记录");

  await workspace("feedback");
  const ticket = await record("待派发");
  await openDetails(ticket, "查看并办理");
  await until(() => evaluate("Boolean(document.querySelector(" + JSON.stringify(namedForm("派发反馈", ticket)) + "))"));
  await submit(namedForm("派发反馈", ticket), {responsibleUnitName: "演示养护单位"});
  await openDetails(ticket, "查看并办理");
  await until(() => evaluate("Boolean(document.querySelector(" + JSON.stringify(namedForm("保存处理记录", ticket)) + "))"));
  await submit(namedForm("保存处理记录", ticket), {handlingDetails: "已核查并修复设施"});
  await openDetails(ticket, "查看并办理");
  await until(() => evaluate("Boolean(document.querySelector(" + JSON.stringify(namedForm("回复并办结", ticket)) + "))"));
  await submit(namedForm("回复并办结", ticket), {replyText: "设施已修复，感谢反馈。"});
  await waitText(ticket + " h3", "已办结");
  console.log("PASS 园林管理机构人员：派发并验收工单，批准认养、签约、公示并登记履约，派发、处理及办结反馈。");
  await signOut();

  await visit("/public/adoption-agreements", "li");
  await waitText("li", "浏览器联动绿地");
  assert.equal(await evaluate('document.querySelector("main").textContent.includes("合成认养申请人")'), false);
  await signIn("demo_public");
  await visit(applicationDetail, "dl");
  await waitText("dl", "已通过");
  await visit(feedbackDetail, "dl");
  await waitText("dl", "设施已修复，感谢反馈。");
  console.log("PASS 公众用户：申请认养、提交反馈，并查看审批状态及办结回复。");
  await signOut();
  console.log("Chrome demo passed: seven roles, eight accounts, five business lines.");
} finally {
  if (socket?.readyState === WebSocket.OPEN) {
    await Promise.race([command("Browser.close").catch(() => {}), pause(1200)]);
    socket.close();
  }
  if (browser.exitCode === null && browser.signalCode === null) {
    const exited = once(browser, "exit");
    browser.kill();
    await Promise.race([exited, pause(1500)]);
  }
}
