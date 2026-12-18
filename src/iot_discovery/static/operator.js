const operatorUi = {
  supported: false,
  policy: null,
  session: null,
};

const operatorCsrfKey = "iot_operator_csrf";
const op = (id) => document.getElementById(id);

function operatorSnapshot() {
  return {
    supported: operatorUi.supported,
    secure: operatorSecureContext(),
    policy: operatorUi.policy ? {...operatorUi.policy} : null,
    session: operatorUi.session ? {...operatorUi.session} : null,
  };
}

function publishOperatorStatus() {
  renderOperatorIndicator();
  const unified = op("unifiedInventoryLink");
  if (unified) unified.hidden = !(operatorUi.policy?.unified_inventory_enabled && operatorUi.session?.authenticated);
  window.dispatchEvent(new CustomEvent("iot-operator-status", {detail: operatorSnapshot()}));
  return operatorSnapshot();
}

function operatorSecureContext() {
  const host = String(location.hostname || "").toLowerCase();
  return location.protocol === "https:" || ["localhost", "127.0.0.1", "::1"].includes(host);
}

function storedOperatorCsrf() {
  try {
    return sessionStorage.getItem(operatorCsrfKey);
  } catch (_) {
    return null;
  }
}

function storeOperatorCsrf(value) {
  try {
    if (value) sessionStorage.setItem(operatorCsrfKey, value);
    else sessionStorage.removeItem(operatorCsrfKey);
  } catch (_) {
    // Session storage is optional; the server-side session still expires automatically.
  }
}

function setOperatorIndicator(label, mode = "disabled") {
  const pill = op("operatorState");
  if (!pill) return;
  pill.classList.remove("online", "operator-ready", "operator-disabled");
  if (mode === "authenticated") pill.classList.add("online");
  else if (mode === "ready") pill.classList.add("operator-ready");
  else pill.classList.add("operator-disabled");
  const span = pill.querySelector("span");
  if (span) span.textContent = label;
}

function operatorStatusSnapshot() {
  return {
    supported: operatorUi.supported,
    secure_context: operatorSecureContext(),
    policy: operatorUi.policy,
    session: operatorUi.session,
    csrf_present: Boolean(storedOperatorCsrf()),
  };
}

window.iotOperatorStatus = operatorStatusSnapshot;

function renderOperatorIndicator() {
  if (!operatorUi.supported) {
    setOperatorIndicator("Operator unavailable");
    return;
  }
  if (operatorUi.policy?.operator_sessions_enabled !== true) {
    setOperatorIndicator("Operator off");
    return;
  }
  if (!operatorSecureContext()) {
    setOperatorIndicator("HTTPS required");
    return;
  }
  if (operatorUi.session?.authenticated === true) {
    setOperatorIndicator("Operator active", "authenticated");
    return;
  }
  setOperatorIndicator("Pair operator", "ready");
}

async function refreshOperatorStatus() {
  try {
    const policyResponse = await fetch("/security-policy", {cache: "no-store"});
    if (!policyResponse.ok) throw new Error("Security policy unavailable");
    operatorUi.policy = await policyResponse.json();
    operatorUi.supported = Object.prototype.hasOwnProperty.call(
      operatorUi.policy, "operator_sessions_enabled"
    );
    if (!operatorUi.supported || operatorUi.policy.operator_sessions_enabled !== true || !operatorSecureContext()) {
      operatorUi.session = null;
      return publishOperatorStatus();
    }
    const sessionResponse = await fetch("/operator/session", {cache: "no-store"});
    operatorUi.session = sessionResponse.ok
      ? await sessionResponse.json()
      : {authenticated: false, reason: "Operator session unavailable."};
    if (sessionResponse.ok && operatorUi.session?.authenticated === true && operatorUi.session?.csrf_token) {
      storeOperatorCsrf(operatorUi.session.csrf_token);
    } else if (sessionResponse.ok && operatorUi.session?.authenticated !== true) {
      storeOperatorCsrf(null);
    }
  } catch (_) {
    operatorUi.supported = false;
    operatorUi.policy = null;
    operatorUi.session = null;
  }
  return publishOperatorStatus();
}

function renderOperatorDialog() {
  const message = op("operatorMessage");
  const pairing = op("operatorPairingForm");
  const logout = op("operatorLogoutWrap");
  pairing?.classList.add("hidden");
  logout?.classList.add("hidden");
  if (!operatorUi.supported) {
    message.textContent = "Operator-session support is not loaded by the running backend yet.";
    return;
  }
  if (operatorUi.policy?.operator_sessions_enabled !== true) {
    message.textContent = "Operator sessions are disabled on the appliance.";
    return;
  }
  if (!operatorSecureContext()) {
    message.textContent = "Open this dashboard over HTTPS before entering a pairing token.";
    return;
  }
  if (operatorUi.session?.authenticated === true) {
    message.textContent = `Authenticated until ${operatorUi.session.expires_at || "session expiry"}.`;
    logout?.classList.remove("hidden");
    return;
  }
  message.textContent = "Enter the 6-digit one-time pairing PIN generated locally on the appliance.";
  pairing?.classList.remove("hidden");
}

function openOperatorDialog() {
  renderOperatorDialog();
  op("operatorDialog")?.showModal();
}

async function pairOperator() {
  const input = op("operatorPairingToken");
  const button = op("operatorPairButton");
  const message = op("operatorMessage");
  let token = String(input?.value || "").trim();
  if (input) input.value = "";
  if (!operatorSecureContext()) {
    message.textContent = "HTTPS is required for LAN pairing.";
    return;
  }
  if (!/^[0-9]{6}$/.test(token)) {
    message.textContent = "Enter a valid 6-digit pairing PIN.";
    token = "";
    return;
  }
  if (button) button.disabled = true;
  try {
    const response = await fetch("/operator/pair", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({token}),
      cache: "no-store",
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || "Pairing failed.");
    storeOperatorCsrf(payload.csrf_token || null);
    await refreshOperatorStatus();
    renderOperatorDialog();
  } catch (error) {
    message.textContent = String(error?.message || error);
  } finally {
    token = "";
    if (button) button.disabled = false;
  }
}

async function logoutOperator() {
  const message = op("operatorMessage");
  const csrf = storedOperatorCsrf();
  if (!csrf) {
    message.textContent = "This tab no longer has the CSRF value; the short-lived session will expire automatically.";
    return;
  }
  try {
    const response = await fetch("/operator/logout", {
      method: "POST",
      headers: {"X-IOT-Operator-CSRF": csrf},
      cache: "no-store",
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || "Logout failed.");
    storeOperatorCsrf(null);
    await refreshOperatorStatus();
    renderOperatorDialog();
  } catch (error) {
    message.textContent = String(error?.message || error);
  }
}

function requireOperatorSessionContext() {
  if (!operatorSecureContext()) throw new Error("HTTPS is required for operator actions.");
  if (operatorUi.session?.authenticated !== true) throw new Error("Pair an operator session first.");
  const csrf = storedOperatorCsrf();
  if (!csrf) throw new Error("This tab no longer has the operator CSRF value; pair again.");
  return csrf;
}

function requireOperatorControlContext() {
  const csrf = requireOperatorSessionContext();
  if (operatorUi.policy?.operator_control_broker_enabled !== true) throw new Error("Operator control broker is closed on the appliance.");
  return csrf;
}

async function operatorControlRequest(profileId, action, confirmation = null) {
  const csrf = requireOperatorControlContext();
  const headers = {"X-IOT-Operator-CSRF": csrf};
  if (confirmation) headers["X-IOT-Operator-Confirmation"] = confirmation;
  const response = await fetch(`/operator/control-session-profiles/${encodeURIComponent(profileId)}/${action}`, {
    method: "POST",
    headers,
    cache: "no-store",
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 403) await refreshOperatorStatus();
    throw new Error(payload.detail || `Operator control ${action} failed.`);
  }
  return payload;
}

async function prepareOperatorSafeControl(profileId) {
  return operatorControlRequest(profileId, "prepare");
}

async function executePreparedOperatorSafeControl(profileId, confirmation) {
  if (!confirmation) throw new Error("Prepared operator confirmation is missing.");
  return operatorControlRequest(profileId, "execute", confirmation);
}

async function setOperatorDeviceArea(deviceId, area) {
  const csrf = requireOperatorSessionContext();
  const response = await fetch(`/operator/devices/${encodeURIComponent(deviceId)}/area`, {
    method: "PUT",
    headers: {"Content-Type": "application/json", "X-IOT-Operator-CSRF": csrf},
    body: JSON.stringify({area: String(area || "").trim() || null}),
    cache: "no-store",
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 403) await refreshOperatorStatus();
    throw new Error(payload.detail || "Area update failed.");
  }
  return payload;
}

async function operatorQuickControlInventory() {
  if (operatorUi.session?.authenticated !== true) throw new Error("Pair an operator session first.");
  const response = await fetch("/operator/quick-control", {cache: "no-store"});
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 403) await refreshOperatorStatus();
    throw new Error(payload.detail || "Quick controls unavailable.");
  }
  return payload;
}

async function operatorQuickControl(deviceId, operation, parameters) {
  const csrf = requireOperatorSessionContext();
  const response = await fetch(`/operator/quick-control/${encodeURIComponent(deviceId)}`, {
    method: "POST",
    headers: {"Content-Type": "application/json", "X-IOT-Operator-CSRF": csrf},
    body: JSON.stringify({operation, parameters: parameters || {}}),
    cache: "no-store",
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 403) await refreshOperatorStatus();
    throw new Error(typeof payload.detail === "string" ? payload.detail : "Device command failed.");
  }
  return payload;
}

async function recordOperatorControlReviewDecision(candidate, decision, note = null) {
  const csrf = requireOperatorSessionContext();
  if (!candidate?.device_id || !candidate?.adapter_id || !candidate?.operation) {
    throw new Error("Control review candidate identity is incomplete.");
  }
  if (!/^[0-9a-f]{64}$/.test(String(candidate.evidence_fingerprint || ""))) {
    throw new Error("Refresh control review evidence before recording a decision.");
  }
  if (!["approved", "rejected"].includes(decision)) {
    throw new Error("Unsupported control review decision.");
  }
  const response = await fetch("/operator/control-review-decisions", {
    method: "POST",
    headers: {"Content-Type": "application/json", "X-IOT-Operator-CSRF": csrf},
    body: JSON.stringify({
      device_id: candidate.device_id,
      adapter_id: candidate.adapter_id,
      operation: candidate.operation,
      decision,
      evidence_fingerprint: candidate.evidence_fingerprint,
      note: String(note || "").trim() || null,
    }),
    cache: "no-store",
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 403) await refreshOperatorStatus();
    throw new Error(payload.detail || "Control review decision failed.");
  }
  return payload;
}

window.iotOperator = Object.freeze({
  getStatus: operatorSnapshot,
  refreshStatus: refreshOperatorStatus,
  prepareSafeControl: prepareOperatorSafeControl,
  executeSafeControl: executePreparedOperatorSafeControl,
  setDeviceArea: setOperatorDeviceArea,
  recordControlReviewDecision: recordOperatorControlReviewDecision,
  quickControlInventory: operatorQuickControlInventory,
  quickControl: operatorQuickControl,
});

op("operatorButton")?.addEventListener("click", openOperatorDialog);
op("closeOperatorDialog")?.addEventListener("click", () => op("operatorDialog")?.close());
op("operatorPairButton")?.addEventListener("click", pairOperator);
op("operatorPairingToken")?.addEventListener("keydown", (event) => {
  if (event.key === "Enter") pairOperator();
});
op("operatorLogoutButton")?.addEventListener("click", logoutOperator);

refreshOperatorStatus();
setInterval(refreshOperatorStatus, 30000);
