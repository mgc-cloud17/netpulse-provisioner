"use strict";

const STORAGE_TOKEN_KEY = "netpulse_jwt_token";
const STORAGE_USER_KEY = "netpulse_user_profile";
const POLL_INTERVAL_MS = 3000;
const TRANSIENT_STATES = new Set([
  "PENDING",
  "VALIDATING",
  "PROVISIONING",
  "DEPROVISIONING",
]);

const STATUS_BADGE_CLASSES = {
  PENDING: "border-slate-600 bg-slate-800 text-slate-200",
  VALIDATING: "border-sky-500/40 bg-sky-500/15 text-sky-300 animate-pulse",
  PROVISIONING: "border-indigo-500/40 bg-indigo-500/15 text-indigo-300 animate-pulse",
  COMPLETED: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
  FAILED: "border-rose-500/40 bg-rose-500/15 text-rose-300",
  DEPROVISIONING: "border-amber-500/40 bg-amber-500/15 text-amber-300 animate-pulse",
  DEPROVISIONED: "border-zinc-600 bg-zinc-800 text-zinc-300",
};

const state = {
  token: sessionStorage.getItem(STORAGE_TOKEN_KEY) || "",
  user: loadStoredUser(),
  requests: [],
  pollTimerId: null,
  activeModalRequestId: null,
  pendingDeprovisionRequest: null,
};

function loadStoredUser() {
  try {
    const raw = sessionStorage.getItem(STORAGE_USER_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function el(tag, className, textContent) {
  const node = document.createElement(tag);
  if (className) {
    node.className = className;
  }
  if (textContent !== undefined && textContent !== null) {
    node.textContent = String(textContent);
  }
  return node;
}

function showToast(message, variant = "info") {
  const container = document.getElementById("toast-container");
  const styles = {
    info: "border-sky-500/40 bg-slate-900 text-sky-200",
    success: "border-emerald-500/40 bg-slate-900 text-emerald-200",
    error: "border-rose-500/40 bg-slate-900 text-rose-200",
  };
  const toast = el(
    "div",
    `rounded-lg border px-3.5 py-2.5 text-xs shadow-xl ${styles[variant] || styles.info}`,
    message,
  );
  container.appendChild(toast);
  window.setTimeout(() => toast.remove(), 4500);
}

function formatUtc(isoValue) {
  if (!isoValue) return "-";
  return String(isoValue).replace("T", " ").slice(0, 19) + "Z";
}

function shortId(uuidStr) {
  return uuidStr ? String(uuidStr).slice(0, 8) : "-";
}

function setSession(token, user) {
  state.token = token;
  state.user = user;
  sessionStorage.setItem(STORAGE_TOKEN_KEY, token);
  sessionStorage.setItem(STORAGE_USER_KEY, JSON.stringify(user));
}

function clearSession() {
  stopPolling();
  state.token = "";
  state.user = null;
  state.requests = [];
  state.activeModalRequestId = null;
  sessionStorage.removeItem(STORAGE_TOKEN_KEY);
  sessionStorage.removeItem(STORAGE_USER_KEY);
}

async function apiFetch(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (state.token) {
    headers.set("Authorization", `Bearer ${state.token}`);
  }

  const response = await fetch(path, { ...options, headers });
  if (response.status === 401 && path !== "/api/v1/auth/login") {
    clearSession();
    renderAuthState();
    showToast("Sesión JWT expirada o inválida. Inicia sesión nuevamente.", "error");
    throw new Error("SESSION_EXPIRED");
  }

  const text = await response.text();
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { detail: text };
    }
  }

  if (!response.ok) {
    const detail = data && data.detail ? data.detail : `HTTP ${response.status}`;
    throw new Error(String(detail));
  }
  return data;
}

function stopPolling() {
  if (state.pollTimerId !== null) {
    window.clearTimeout(state.pollTimerId);
    state.pollTimerId = null;
  }
  updatePollingIndicator(false);
}

function updatePollingIndicator(active) {
  const dot = document.getElementById("polling-dot");
  const label = document.getElementById("polling-label");
  if (active) {
    dot.className = "h-2 w-2 rounded-full bg-emerald-400 animate-ping";
    label.textContent = "Sincronizando (3s)";
  } else {
    dot.className = "h-2 w-2 rounded-full bg-slate-500";
    label.textContent = "En reposo";
  }
}

function schedulePollingIfNeeded() {
  if (state.pollTimerId !== null) {
    window.clearTimeout(state.pollTimerId);
    state.pollTimerId = null;
  }
  const hasTransient = state.requests.some((r) => TRANSIENT_STATES.has(r.status));
  updatePollingIndicator(hasTransient);
  if (!hasTransient || !state.token) {
    return;
  }
  state.pollTimerId = window.setTimeout(async () => {
    state.pollTimerId = null;
    await refreshDashboard({ silent: true });
  }, POLL_INTERVAL_MS);
}

function renderAuthState() {
  const loginSection = document.getElementById("login-section");
  const dashboardView = document.getElementById("dashboard-view");
  const sessionBar = document.getElementById("session-bar");
  const auditSection = document.getElementById("audit-section");

  if (!state.token || !state.user) {
    loginSection.classList.remove("hidden");
    dashboardView.classList.add("hidden");
    sessionBar.classList.add("hidden");
    auditSection.classList.add("hidden");
    return;
  }

  loginSection.classList.add("hidden");
  dashboardView.classList.remove("hidden");
  sessionBar.classList.remove("hidden");

  document.getElementById("current-username").textContent = state.user.username;
  const roleBadge = document.getElementById("current-role-badge");
  roleBadge.textContent = state.user.role;
  roleBadge.className =
    state.user.role === "sre_admin"
      ? "rounded-full border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 font-mono text-[11px] font-semibold uppercase text-amber-300"
      : "rounded-full border border-sky-500/40 bg-sky-500/15 px-2 py-0.5 font-mono text-[11px] font-semibold uppercase text-sky-300";

  const scopeSubtitle = document.getElementById("requests-scope-subtitle");
  if (state.user.role === "sre_admin") {
    scopeSubtitle.textContent = "Vista global SRE: inventario completo, aprobaciones y bajas.";
    auditSection.classList.remove("hidden");
  } else {
    scopeSubtitle.textContent = "Vista developer: únicamente tus propias solicitudes.";
    auditSection.classList.add("hidden");
  }
}

function createStatusBadge(status) {
  const classes = STATUS_BADGE_CLASSES[status] || STATUS_BADGE_CLASSES.PENDING;
  return el(
    "span",
    `inline-flex items-center rounded-full border px-2 py-0.5 font-mono text-[11px] font-semibold ${classes}`,
    status,
  );
}

function renderStats(items) {
  document.getElementById("stat-total").textContent = String(items.length);
  document.getElementById("stat-active-jobs").textContent = String(
    items.filter((r) => TRANSIENT_STATES.has(r.status)).length,
  );
  document.getElementById("stat-completed").textContent = String(
    items.filter((r) => r.status === "COMPLETED").length,
  );
  document.getElementById("stat-failed").textContent = String(
    items.filter((r) => r.status === "FAILED").length,
  );
}

function renderRequestsTable(items) {
  const tbody = document.getElementById("requests-tbody");
  tbody.replaceChildren();

  if (!items.length) {
    const tr = el("tr");
    const td = el("td", "px-4 py-6 text-center text-slate-500", "Sin solicitudes registradas.");
    td.colSpan = 8;
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }

  const isAdmin = state.user && state.user.role === "sre_admin";

  for (const req of items) {
    const tr = el("tr", "hover:bg-slate-900/60 transition");

    const tdId = el("td", "px-3 py-2.5 font-mono text-slate-300", shortId(req.request_id));
    tdId.title = req.request_id;

    const tdTenant = el("td", "px-3 py-2.5");
    tdTenant.appendChild(el("span", "font-medium text-slate-100", req.tenant));
    tdTenant.appendChild(
      el(
        "span",
        "ml-1.5 rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] text-slate-300",
        req.environment,
      ),
    );
    tdTenant.appendChild(el("p", "mt-0.5 max-w-xs truncate text-[11px] text-slate-400", req.description));

    const tdUser = el("td", "px-3 py-2.5 font-mono text-slate-300", req.requester_username);

    const tdStatus = el("td", "px-3 py-2.5");
    tdStatus.appendChild(createStatusBadge(req.status));
    if (req.requires_approval && req.status === "PENDING") {
      tdStatus.appendChild(
        el("p", "mt-1 text-[10px] text-amber-300", "Requiere aprobación SRE"),
      );
    }

    const tdVlan = el(
      "td",
      "px-3 py-2.5 font-mono text-slate-200",
      req.vlan_id ? `VLAN ${req.vlan_id}` : "-",
    );

    const tdNet = el("td", "px-3 py-2.5 font-mono");
    tdNet.appendChild(
      el("div", "text-slate-200", req.ip_prefix || `/${req.subnet_size} pendiente`),
    );
    if (req.gateway_ip) {
      tdNet.appendChild(el("div", "text-[11px] text-slate-400", `gw ${req.gateway_ip}`));
    }

    const tdTime = el("td", "px-3 py-2.5 font-mono text-[11px] text-slate-400", formatUtc(req.updated_at));

    const tdActions = el("td", "px-3 py-2.5 text-right");
    const actionWrap = el("div", "inline-flex flex-wrap justify-end gap-1.5");

    const logsBtn = el(
      "button",
      "rounded border border-slate-700 bg-slate-800 px-2 py-1 text-[11px] font-medium text-slate-200 hover:bg-slate-700",
      "Ver Logs Ansible",
    );
    logsBtn.type = "button";
    logsBtn.addEventListener("click", () => openLogsModal(req.request_id));
    actionWrap.appendChild(logsBtn);

    if (isAdmin && req.status === "PENDING") {
      const approveBtn = el(
        "button",
        "rounded border border-amber-500/40 bg-amber-500/15 px-2 py-1 text-[11px] font-medium text-amber-200 hover:bg-amber-500/25",
        "Aprobar",
      );
      approveBtn.type = "button";
      approveBtn.addEventListener("click", () => handleApprove(req.request_id));
      actionWrap.appendChild(approveBtn);
    }

    if (isAdmin && (req.status === "COMPLETED" || req.status === "FAILED")) {
      const deprovBtn = el(
        "button",
        "rounded border border-rose-500/40 bg-rose-500/15 px-2 py-1 text-[11px] font-medium text-rose-200 hover:bg-rose-500/25",
        "Desaprovisionar",
      );
      deprovBtn.type = "button";
      deprovBtn.addEventListener("click", () => promptDeprovision(req));
      actionWrap.appendChild(deprovBtn);
    }

    tdActions.appendChild(actionWrap);
    tr.append(tdId, tdTenant, tdUser, tdStatus, tdVlan, tdNet, tdTime, tdActions);
    tbody.appendChild(tr);
  }
}

function renderAuditTable(items) {
  const tbody = document.getElementById("audit-tbody");
  tbody.replaceChildren();

  if (!items.length) {
    const tr = el("tr");
    const td = el("td", "px-4 py-6 text-center text-slate-500", "Sin eventos de auditoría.");
    td.colSpan = 6;
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }

  for (const item of items) {
    const tr = el("tr", "hover:bg-slate-900/60");
    tr.appendChild(el("td", "px-3 py-2 font-mono text-[11px] text-slate-400", formatUtc(item.occurred_at)));
    const tdReq = el("td", "px-3 py-2 font-mono text-slate-300", shortId(item.request_id));
    tdReq.title = item.request_id;
    tr.appendChild(tdReq);

    const transitionLabel = item.from_state ? `${item.from_state} -> ${item.to_state}` : `INIT -> ${item.to_state}`;
    tr.appendChild(el("td", "px-3 py-2 font-mono text-slate-200", transitionLabel));
    tr.appendChild(el("td", "px-3 py-2 font-mono text-slate-300", `${item.actor_username} (${item.actor_role})`));

    const netInfo = item.vlan_id ? `VLAN ${item.vlan_id} · ${item.ip_prefix || "-"}` : "-";
    tr.appendChild(el("td", "px-3 py-2 font-mono text-slate-300", netInfo));
    tr.appendChild(el("td", "px-3 py-2 max-w-md truncate text-slate-400", item.reason || "-"));
    tbody.appendChild(tr);
  }
}

async function refreshDashboard({ silent = false } = {}) {
  if (!state.token || !state.user) return;
  try {
    const data = await apiFetch("/api/v1/requests?limit=50&offset=0");
    state.requests = data.items || [];
    renderStats(state.requests);
    renderRequestsTable(state.requests);
    schedulePollingIfNeeded();

    if (state.user && state.user.role === "sre_admin") {
      const auditData = await apiFetch("/api/v1/audit?limit=50&offset=0");
      renderAuditTable(auditData.items || []);
    }

    const logsDialog = document.getElementById("logs-dialog");
    if (logsDialog.open && state.activeModalRequestId) {
      await loadLogsDetail(state.activeModalRequestId);
    }
  } catch (err) {
    if (!silent && err.message !== "SESSION_EXPIRED") {
      showToast(`Error al actualizar inventario: ${err.message}`, "error");
    }
  }
}

async function openLogsModal(requestId) {
  state.activeModalRequestId = requestId;
  const dialog = document.getElementById("logs-dialog");
  await loadLogsDetail(requestId);
  if (!dialog.open) {
    dialog.showModal();
  }
}

async function loadLogsDetail(requestId) {
  try {
    const detail = await apiFetch(`/api/v1/requests/${requestId}`);
    document.getElementById("logs-dialog-subtitle").textContent =
      `request_id=${detail.request_id} · estado=${detail.status}`;

    const meta = document.getElementById("logs-dialog-meta");
    meta.replaceChildren(
      el("div", null, `Tenant: ${detail.tenant} (${detail.environment})`),
      el("div", null, `VLAN / Prefijo: ${detail.vlan_id || "-"} / ${detail.ip_prefix || "-"}`),
      el("div", null, `Rollback NetBox: ${detail.rollback_status}`),
    );

    const transitionsList = document.getElementById("logs-dialog-transitions");
    transitionsList.replaceChildren();
    for (const tr of detail.transitions || []) {
      const li = el(
        "li",
        "flex flex-wrap items-center justify-between gap-2 rounded border border-slate-800 bg-slate-950 px-3 py-1.5",
      );
      const left = el(
        "span",
        "font-mono text-slate-200",
        `${tr.from_state || "INIT"} -> ${tr.to_state} (${tr.actor_username})`,
      );
      const right = el("span", "font-mono text-[11px] text-slate-400", formatUtc(tr.occurred_at));
      li.append(left, right);
      if (tr.reason) {
        li.appendChild(el("p", "w-full text-[11px] text-slate-400", tr.reason));
      }
      transitionsList.appendChild(li);
    }

    const execWrap = document.getElementById("logs-dialog-executions");
    execWrap.replaceChildren();
    if (!detail.execution_logs || detail.execution_logs.length === 0) {
      execWrap.appendChild(
        el("p", "rounded border border-slate-800 bg-slate-950 p-3 text-slate-500", "Aún no hay salidas registradas de ansible-runner."),
      );
      return;
    }

    for (const log of detail.execution_logs) {
      const card = el("div", "rounded-lg border border-slate-800 bg-slate-950 p-3");
      card.appendChild(
        el(
          "div",
          "mb-2 flex flex-wrap items-center justify-between gap-2 font-mono text-[11px] text-slate-300",
          `${log.playbook_name} | status=${log.runner_status} | rc=${log.return_code ?? "-"} | ${log.duration_seconds ?? "-"}s`,
        ),
      );
      if (log.stdout) {
        card.appendChild(el("p", "mb-1 text-[10px] uppercase text-emerald-400", "stdout"));
        card.appendChild(
          el("pre", "max-h-48 overflow-auto whitespace-pre-wrap rounded bg-slate-900 p-2 font-mono text-[11px] text-slate-200", log.stdout),
        );
      }
      if (log.stderr) {
        card.appendChild(el("p", "mt-2 mb-1 text-[10px] uppercase text-rose-400", "stderr"));
        card.appendChild(
          el("pre", "max-h-40 overflow-auto whitespace-pre-wrap rounded bg-slate-900 p-2 font-mono text-[11px] text-rose-200", log.stderr),
        );
      }
      execWrap.appendChild(card);
    }
  } catch (err) {
    if (err.message !== "SESSION_EXPIRED") {
      showToast(`No se pudieron cargar los logs: ${err.message}`, "error");
    }
  }
}

async function handleApprove(requestId) {
  try {
    await apiFetch(`/api/v1/requests/${requestId}/approve`, { method: "POST" });
    showToast(`Solicitud ${shortId(requestId)} aprobada y en ejecución.`, "success");
    await refreshDashboard();
  } catch (err) {
    if (err.message !== "SESSION_EXPIRED") {
      showToast(`Error al aprobar: ${err.message}`, "error");
    }
  }
}

function promptDeprovision(req) {
  state.pendingDeprovisionRequest = req;
  const dialog = document.getElementById("deprovision-dialog");
  document.getElementById("deprov-reason").value = "";
  document.getElementById("deprov-dialog-body").textContent =
    `Se eliminará la subinterfaz eth0.${req.vlan_id ?? "?"} en target-edge-node y se liberará ${req.ip_prefix || "el prefijo"} en NetBox (${req.tenant}/${req.environment}).`;
  dialog.showModal();
}

async function executeDeprovision(req, reason) {
  try {
    await apiFetch(`/api/v1/requests/${req.request_id}/deprovision`, {
      method: "POST",
      body: JSON.stringify({ reason: reason || null }),
    });
    showToast(`Desaprovisionamiento iniciado para ${shortId(req.request_id)}.`, "info");
    await refreshDashboard();
  } catch (err) {
    if (err.message !== "SESSION_EXPIRED") {
      showToast(`Error al desaprovisionar: ${err.message}`, "error");
    }
  }
}

function installDialogLightDismissFallback() {
  if ("closedBy" in HTMLDialogElement.prototype) return;
  const outside = (e, dialog) => {
    const r = dialog.getBoundingClientRect();
    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
  };
  for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
    let pressedOutside = false;
    dialog.addEventListener("pointerdown", (e) => {
      pressedOutside = outside(e, dialog);
    });
    dialog.addEventListener("pointerup", (e) => {
      if (pressedOutside && outside(e, dialog)) dialog.close();
    });
  }
}

function bindEvents() {
  for (const btn of document.querySelectorAll(".demo-user-btn")) {
    btn.addEventListener("click", () => {
      document.getElementById("login-username").value = btn.dataset.demoUser || "";
      document.getElementById("login-password").focus();
    });
  }

  document.getElementById("toggle-password-btn").addEventListener("click", (e) => {
    const input = document.getElementById("login-password");
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    e.currentTarget.textContent = show ? "Ocultar" : "Mostrar";
  });

  document.getElementById("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errorBox = document.getElementById("login-error");
    errorBox.classList.add("hidden");
    const submitBtn = document.getElementById("login-submit-btn");
    submitBtn.disabled = true;

    const username = document.getElementById("login-username").value.trim();
    const password = document.getElementById("login-password").value;

    try {
      const data = await apiFetch("/api/v1/auth/login", {
        method: "POST",
        body: JSON.stringify({ username, password }),
      });
      setSession(data.access_token, data.user);
      document.getElementById("login-password").value = "";
      renderAuthState();
      showToast(`Sesión iniciada como ${data.user.username} (${data.user.role}).`, "success");
      await refreshDashboard();
    } catch (err) {
      errorBox.textContent = err.message;
      errorBox.classList.remove("hidden");
    } finally {
      submitBtn.disabled = false;
    }
  });

  document.getElementById("logout-btn").addEventListener("click", () => {
    clearSession();
    renderAuthState();
    showToast("Sesión cerrada.", "info");
  });

  document.getElementById("provision-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const submitBtn = document.getElementById("provision-submit-btn");
    submitBtn.disabled = true;

    const payload = {
      tenant: document.getElementById("req-tenant").value.trim(),
      environment: document.getElementById("req-environment").value,
      subnet_size: Number(document.getElementById("req-subnet-size").value),
      description: document.getElementById("req-description").value.trim(),
    };

    try {
      const created = await apiFetch("/api/v1/requests", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      document.getElementById("req-description").value = "";
      showToast(`Solicitud ${shortId(created.request_id)} enviada (${created.status}).`, "success");
      await refreshDashboard();
    } catch (err) {
      if (err.message !== "SESSION_EXPIRED") {
        showToast(`Error al crear solicitud: ${err.message}`, "error");
      }
    } finally {
      submitBtn.disabled = false;
    }
  });

  document.getElementById("refresh-btn").addEventListener("click", () => refreshDashboard());
  document.getElementById("refresh-audit-btn").addEventListener("click", () => refreshDashboard());

  document.getElementById("logs-dialog").addEventListener("close", () => {
    state.activeModalRequestId = null;
  });

  const deprovDialog = document.getElementById("deprovision-dialog");
  deprovDialog.addEventListener("close", async () => {
    const choice = deprovDialog.returnValue;
    deprovDialog.returnValue = "";
    const targetReq = state.pendingDeprovisionRequest;
    state.pendingDeprovisionRequest = null;
    if (choice === "confirm" && targetReq) {
      const reason = document.getElementById("deprov-reason").value.trim();
      await executeDeprovision(targetReq, reason);
    }
  });
}

document.addEventListener("DOMContentLoaded", async () => {
  installDialogLightDismissFallback();
  bindEvents();
  renderAuthState();
  if (state.token && state.user) {
    await refreshDashboard();
  }
});
