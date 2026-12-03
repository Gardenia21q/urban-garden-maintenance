const form = document.querySelector("#operation-form");
const selection = document.querySelector("#operation");
const identifier = document.querySelector("#identifier");
const payload = document.querySelector("#payload");
const photo = document.querySelector("#photo");
const statusLine = document.querySelector("#operation-status");
const result = document.querySelector("#operation-result");
const operations = JSON.parse(document.querySelector("#available-operations").textContent);

function selectOperation() {
  const [, method, path, defaults] = operations[Number(selection.value)];
  const withIdentifier = path.includes("{id}") || method === "UPLOAD";
  document.querySelector("#identifier-field").hidden = !withIdentifier;
  identifier.required = withIdentifier;
  document.querySelector("#payload-field").hidden = defaults === null || method === "UPLOAD";
  document.querySelector("#photo-field").hidden = method !== "UPLOAD";
  photo.required = method === "UPLOAD";
  payload.value = defaults === null ? "" : JSON.stringify(defaults, null, 2);
}

selection.addEventListener("change", selectOperation);
selectOperation();

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const [, method, path, defaults] = operations[Number(selection.value)];
  const headers = {"X-CSRF-Token": form.dataset.csrf};
  const options = {headers, method: method === "UPLOAD" ? "POST" : method};
  result.textContent = "";
  statusLine.textContent = "处理中…";
  try {
    if (method === "UPLOAD") {
      const data = new FormData();
      data.append("context", defaults.context);
      data.append("workOrderId", identifier.value);
      data.append("file", photo.files[0]);
      options.body = data;
    } else if (defaults !== null) {
      headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(JSON.parse(payload.value));
    }
    const response = await fetch("/api/v1" + path.replace("{id}", encodeURIComponent(identifier.value)), options);
    statusLine.textContent = response.ok ? "操作成功" : `操作未通过（${response.status}）`;
    result.textContent = JSON.stringify(await response.json(), null, 2);
  } catch (error) {
    statusLine.textContent = error instanceof SyntaxError ? "请检查 JSON 格式。" : "请求失败，请稍后重试。";
  }
});
