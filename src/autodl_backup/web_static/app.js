const byId = (id) => document.getElementById(id);
const local = { name: "local", path: "", root: "", ready: false, pending: 0 };
const remote = { name: "remote", path: "/", root: "/", ready: false, pending: 0 };
const state = { source: null, destination: null, connected: false, submitting: false };

const fragment = new URLSearchParams(location.hash.slice(1));
let token = fragment.get("access") || "";
try {
  if (token) sessionStorage.setItem("autodl-access", token);
  else token = sessionStorage.getItem("autodl-access") || "";
} catch {
  // The current page can still use its in-memory token.
}
if (fragment.has("access")) history.replaceState(null, "", "/");

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function icon(name, className) {
  const namespace = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(namespace, "svg");
  const use = document.createElementNS(namespace, "use");
  svg.setAttribute("aria-hidden", "true");
  if (className) svg.setAttribute("class", className);
  use.setAttribute("href", "#" + name);
  svg.append(use);
  return svg;
}

async function api(route, payload) {
  const headers = { Authorization: "Bearer " + token };
  const options = { headers, cache: "no-store" };
  if (payload !== undefined) {
    options.method = "POST";
    headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(payload);
  }
  let response;
  try {
    response = await fetch("/api/" + route, options);
  } catch {
    throw new Error("工作台连接中断。请检查 SSH 隧道。");
  }
  const data = await response.json();
  if (response.status === 401) {
    byId("global-error").hidden = false;
    byId("global-error").textContent = data.error;
  }
  if (!response.ok) {
    const failure = new Error(data.error || "请求失败。");
    failure.category = data.category;
    throw failure;
  }
  return data;
}

function message(text, error = false) {
  const notice = byId("message");
  notice.textContent = text;
  notice.classList.toggle("error", error);
}

function placeholder(pane, text, isError = false) {
  const row = element("li", "empty");
  if (isError) row.setAttribute("role", "alert");
  row.append(icon(pane === local ? "folder" : "cloud"), element("p", "", text));
  byId(pane.name + "-list").replaceChildren(row);
}

function child(path, name) {
  return path ? path.replace(/\/$/, "") + "/" + name : name;
}

function parent(path, root) {
  const index = path.lastIndexOf("/");
  return path.slice(0, Math.max(0, index)) || root;
}

function localDisplay(path) {
  if (!path) return local.root;
  return child(local.root.replace(/\\/g, "/"), path);
}

function formatBytes(size) {
  if (typeof size !== "number") return size;
  if (size < 1024) return size + " B";
  const unit = Math.min(Math.floor(Math.log(size) / Math.log(1024)), 4);
  return (size / (1024 ** unit)).toFixed(1) + " " + ["B", "KiB", "MiB", "GiB", "TiB"][unit];
}

function updateControls() {
  byId("local-up").disabled = !local.ready || !local.path || !!local.pending;
  byId("use-source").disabled = !local.ready || !!local.pending;
  byId("remote-up").disabled = !remote.ready || remote.path === "/" || !!remote.pending;
  byId("remote-refresh").disabled = !state.connected || !!remote.pending;
  byId("mkdir-toggle").disabled = !remote.ready || !!remote.pending;
  byId("use-destination").disabled = !remote.ready || !!remote.pending;
  byId("start-backup").disabled = !state.connected || state.source === null
    || state.destination === null || state.submitting;
  const source = state.source === null ? "" : localDisplay(state.source);
  byId("source-choice").textContent = source || "尚未选择";
  byId("source-choice").title = source;
  byId("destination-choice").textContent = state.destination || "尚未选择";
  byId("destination-choice").title = state.destination || "";
}

function showFolder(pane, path, result) {
  pane.path = path;
  pane.root = result.root || pane.root;
  pane.ready = true;
  const label = byId(pane.name + "-path");
  label.textContent = pane === local ? localDisplay(path) : path;
  label.title = label.textContent;
  const list = byId(pane.name + "-list");
  if (result.entries.length === 0) {
    placeholder(pane, "此目录为空");
  } else {
    const rows = document.createDocumentFragment();
    for (const entry of result.entries) {
      const wrap = element("li", "item");
      const row = element(entry.directory ? "button" : "div", entry.directory ? "row folder" : "row");
      row.title = entry.name;
      row.append(icon(entry.directory ? "folder" : "file"), element("span", "name", entry.name));
      if (entry.directory) {
        row.type = "button";
        row.append(icon("next", "chevron"));
        row.addEventListener("click", () => navigate(pane, child(path, entry.name)));
      } else {
        row.append(element("span", "size", formatBytes(entry.size)));
      }
      wrap.append(row);
      rows.append(wrap);
    }
    list.replaceChildren(rows);
    list.scrollTop = 0;
  }
  if (pane === local) byId("local-count").textContent = result.entries.length + " 项";
  updateControls();
}

async function navigate(pane, path) {
  if (pane.pending) return;
  pane.pending += 1;
  updateControls();
  if (!pane.ready) placeholder(pane, "正在读取目录…");
  byId(pane.name + "-list").setAttribute("aria-busy", "true");
  try {
    showFolder(pane, path, await api(pane.name + "?path=" + encodeURIComponent(path)));
  } catch (error) {
    if (pane === remote && error.category === "auth") showDisconnected();
    if (pane.ready || pane === remote) message(error.message, true);
    else placeholder(pane, error.message, true);
  } finally {
    pane.pending -= 1;
    byId(pane.name + "-list").setAttribute("aria-busy", "false");
    updateControls();
  }
}

function toggle(panel, button, open) {
  panel.hidden = !open;
  button.setAttribute("aria-expanded", String(open));
}

function setConnected(connected) {
  state.connected = connected;
  byId("session-dot").classList.toggle("connected", connected);
  byId("session-label").textContent = connected ? "网盘已连接" : "连接百度网盘";
}

function showDisconnected() {
  setConnected(false);
  state.destination = null;
  remote.ready = false;
  remote.path = "/";
  byId("remote-path").textContent = "/";
  placeholder(remote, "连接百度网盘后即可浏览目录");
  const button = element("button", "button secondary", "连接百度网盘");
  button.type = "button";
  button.addEventListener("click", openConnectionPanel);
  byId("remote-list").firstChild.append(button);
}

function openConnectionPanel() {
  toggle(byId("connection-panel"), byId("connect-toggle"), true);
  byId("connect-existing").focus();
}

let connecting = false;
async function connect(payload = {}, quiet = false) {
  if (connecting || remote.pending) return;
  connecting = true;
  remote.pending += 1;
  byId("connect-existing").disabled = true;
  byId("connect-cookie").disabled = true;
  updateControls();
  if (!remote.ready) placeholder(remote, "正在验证网盘会话…");
  try {
    const result = await api("connect", payload);
    if (payload.cookie) state.destination = null;
    setConnected(true);
    showFolder(remote, "/", result);
    if (!quiet) {
      toggle(byId("connection-panel"), byId("connect-toggle"), false);
      byId("connect-toggle").focus();
      message("百度网盘已连接。");
    }
  } catch (error) {
    if (!state.connected || error.category === "auth" || payload.cookie) showDisconnected();
    if (!quiet || error.category === "dependency") message(error.message, true);
  } finally {
    connecting = false;
    remote.pending -= 1;
    byId("connect-existing").disabled = false;
    byId("connect-cookie").disabled = false;
    updateControls();
  }
}

const labels = { PENDING: "等待启动", RUNNING: "传输中", PAUSED: "已暂停", SUCCESS: "已完成", FAILED: "有失败" };
let refreshing = false;
async function refreshTasks() {
  if (refreshing) return;
  refreshing = true;
  try {
    const { tasks } = await api("tasks");
    const list = byId("tasks");
    if (tasks.length === 0) {
      list.replaceChildren(element("li", "task-empty", "暂无传输任务"));
      return;
    }
    const rows = tasks.map((task) => {
      const row = element("li", "task");
      const details = element("div");
      details.append(element("strong", "", task.destination));
      const count = task.files ? " · 已确认 " + task.success + "/" + task.files + " 个文件" : "";
      const failed = task.failed ? " · 失败 " + task.failed + " 个" : "";
      details.append(element("p", "muted", task.phase + count + failed + " · " + task.id));
      const status = element("span", "task-state" + (task.status === "FAILED" ? " failed" : ""), labels[task.status] || task.status);
      row.append(details, status);
      return row;
    });
    list.replaceChildren(...rows);
  } catch {
    // A disconnected tunnel also affects directory requests, which display the error.
  } finally {
    refreshing = false;
  }
}

byId("local-refresh").addEventListener("click", () => navigate(local, local.path));
byId("remote-refresh").addEventListener("click", () => navigate(remote, remote.path));
byId("local-up").addEventListener("click", () => navigate(local, parent(local.path, "")));
byId("remote-up").addEventListener("click", () => navigate(remote, parent(remote.path, "/")));
byId("use-source").addEventListener("click", () => { state.source = local.path; updateControls(); });
byId("use-destination").addEventListener("click", () => { state.destination = remote.path; updateControls(); });
byId("connect-toggle").addEventListener("click", () => {
  const panel = byId("connection-panel");
  toggle(panel, byId("connect-toggle"), panel.hidden);
});
byId("connect-existing").addEventListener("click", () => connect());
byId("cookie-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const input = byId("cookie");
  if (!byId("ack").checked || !input.value.trim()) {
    message("请填写 Cookie 并确认进程参数风险。", true);
    return;
  }
  const payload = { cookie: input.value, acknowledged: true };
  input.value = "";
  byId("ack").checked = false;
  connect(payload);
});
byId("mkdir-toggle").addEventListener("click", () => {
  const form = byId("mkdir-form");
  const opening = form.hidden;
  toggle(form, byId("mkdir-toggle"), opening);
  if (opening) byId("new-name").focus();
});
byId("mkdir-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (remote.pending) return;
  remote.pending += 1;
  updateControls();
  try {
    const input = byId("new-name");
    const data = await api("mkdir", { parent: remote.path, name: input.value.trim() });
    input.value = "";
    toggle(byId("mkdir-form"), byId("mkdir-toggle"), false);
    showFolder(remote, data.path, data);
    message("已打开新建目录。");
  } catch (error) {
    if (error.category === "auth") showDisconnected();
    message(error.message, true);
  } finally {
    remote.pending -= 1;
    updateControls();
  }
});
byId("start-backup").addEventListener("click", async () => {
  if (state.submitting) return;
  state.submitting = true;
  updateControls();
  message("正在创建后台任务…");
  try {
    const task = await api("backup", { source: state.source, destination: state.destination });
    message("已提交任务 " + task.id + "，可在下方查看进度。");
    await refreshTasks();
  } catch (error) {
    if (error.category === "auth") showDisconnected();
    message(error.message, true);
  } finally {
    state.submitting = false;
    updateControls();
  }
});

if (token) {
  navigate(local, "");
  connect({}, true);
  refreshTasks();
  setInterval(refreshTasks, 2000);
} else {
  byId("global-error").hidden = false;
  byId("global-error").textContent = "请使用 SSH 终端输出的完整访问链接。";
  placeholder(local, "等待工作台连接");
  placeholder(remote, "等待工作台连接");
}
