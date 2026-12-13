const state = {
  devices: [],
  candidates: [],
  filter: "all",
  search: "",
  sort: {key: null, dir: 1},
  selected: null,
  liveState: {},
  homeHero: null,
  homePhotoFailed: false,
  socket: null,
  operatorStatus: null,
  safeControlPlan: null,
  safeControlProfile: null,
  operatorControlReadiness: null,
  controlCatalog: null,
  controlInventory: null,
  controlReviewQueue: null,
  controlProfileProposals: null,
  controlTargetContracts: null,
  areaInventory: null,
  operatorLeaseDeadlineMs: null,
  operatorLeaseTimer: null,
  stats: {},
  live: false,
  storage: null,
  lastActivity: null,
  activityFilter: "all",
};

const $ = (id) => document.getElementById(id);
const els = {
  rows: $("deviceRows"),
  empty: $("emptyState"),
  visible: $("visibleCount"),
  activity: $("activity"),
  scan: $("scanButton"),
  scanStatus: $("scanStatus"),
  live: $("liveState"),
  dialog: $("deviceDialog"),
  detail: $("deviceDetail"),
  detailName: $("detailName"),
  detailId: $("detailId"),
};

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function namePenalty(value) {
  const lower = value.toLowerCase();
  let penalty = 0;
  if (lower.endsWith(".local") || lower.startsWith("192-168-")) penalty += 100;
  if (["googlerpc", "defaultdomain"].includes(lower) || lower.startsWith("amzn.dmgr:")) penalty += 100;
  if (value.includes("/") || value.includes(",")) penalty += 60;
  const compact = value.replaceAll("-", "").replaceAll("_", "");
  if (compact.length >= 16 && /^[0-9a-f]+$/i.test(compact)) penalty += 80;
  return [penalty, value.length, lower];
}

function displayName(device) {
  const overrideName = String(device.metadata?.override?.name || "").trim();
  if (overrideName) return overrideName;
  const kasaAlias = String(device.metadata?.kasa?.authenticated_alias || "").trim();
  if (kasaAlias) return kasaAlias;
  const names = [...(device.names || [])];
  if (names.length) {
    names.sort((a, b) => {
      const sa = namePenalty(a), sb = namePenalty(b);
      return sa[0] - sb[0] || sa[1] - sb[1] || sa[2].localeCompare(sb[2]);
    });
    return names[0];
  }
  const ips = (device.ip_addresses || []).filter((x) => !x.includes(":"));
  return ips[0] || (device.ble_addresses || [])[0] || device.id;
}

function primaryAddress(device) {
  const ipv4 = (device.ip_addresses || []).find((x) => !x.includes(":"));
  if (ipv4) return ipv4;
  return (device.ble_addresses || [])[0] || "—";
}

function protocolLabels(device) {
  const labels = new Set(device.sources || []);
  for (const cap of device.capabilities || []) {
    const head = cap.split(".")[0];
    if (["matter", "homekit", "smartthings", "thread", "media"].includes(head)) labels.add(head);
  }
  return [...labels].slice(0, 5);
}

function categoryLabel(value) {
  return String(value || "unknown").replaceAll("_", " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

function formatSeenAge(lastSeen, now = Date.now()) {
  const stamp = Date.parse(lastSeen || "");
  if (!Number.isFinite(stamp)) return "Unknown";
  const seconds = Math.max(0, Math.round((now - stamp) / 1000));
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  return `${Math.round(hours / 24)}d ago`;
}

function recencyState(device, now = Date.now()) {
  const stamp = Date.parse(device.last_seen || "");
  if (!Number.isFinite(stamp)) return {label: "Unknown", age: "Unknown"};
  const ageSeconds = Math.max(0, (now - stamp) / 1000);
  if (ageSeconds <= 180) return {label: "Recent", age: formatSeenAge(device.last_seen, now)};
  if (ageSeconds <= 900) return {label: "Aging", age: formatSeenAge(device.last_seen, now)};
  return {label: "Stale", age: formatSeenAge(device.last_seen, now)};
}

function renderKasaState(payload) {
  const power = payload?.is_on === true ? "On" : payload?.is_on === false ? "Off" : "Unknown";
  const brightness = Number.isFinite(payload?.brightness) ? `${payload.brightness}%` : "Not supported";
  const alias = String(payload?.alias || payload?.device_name || "Unknown");
  const model = String(payload?.model || "Unknown");
  return `<div class="kasa-state-grid">
    <div><span>Power</span><strong>${escapeHtml(power)}</strong></div>
    <div><span>Brightness</span><strong>${escapeHtml(brightness)}</strong></div>
    <div><span>Model</span><strong>${escapeHtml(model)}</strong></div>
    <div><span>Alias</span><strong>${escapeHtml(alias)}</strong></div>
  </div>`;
}

function liveStateLabel(key) {
  const labels = {
    "power.on": "Power",
    "light.brightness": "Brightness",
    "media.volume": "Volume",
    "media.muted": "Muted",
    "media.transport_state": "Transport",
    "media.transport_status": "Transport status",
    "media.transport_speed": "Speed",
  };
  return labels[key] || key;
}

function liveStateValue(key, value) {
  if (key === "power.on") return value === true ? "On" : value === false ? "Off" : "Unknown";
  if (key === "light.brightness") return Number.isFinite(value) ? `${value}%` : "Unknown";
  if (key === "media.volume") return Number.isFinite(value) ? `${value}%` : "Unknown";
  if (key === "media.muted") return value === true ? "Yes" : value === false ? "No" : "Unknown";
  return String(value ?? "Unknown");
}

function liveStateAge(seconds) {
  if (!Number.isFinite(seconds)) return "unknown age";
  if (seconds < 60) return `${Math.round(seconds)}s old`;
  return `${Math.round(seconds / 60)}m old`;
}

function renderNormalizedLiveState(payload) {
  if (!payload?.available) return '<span class="subtext">No current normalized state cached.</span>';
  const fields = Object.entries(payload.fields || {});
  if (!fields.length) return '<span class="subtext">No current normalized state cached.</span>';
  return `<div class="live-state-grid">${fields.map(([key, field]) => `
    <div class="live-state-field">
      <span>${escapeHtml(liveStateLabel(key))}</span>
      <strong>${escapeHtml(liveStateValue(key, field?.value))}</strong>
      <small>${escapeHtml(field?.source || "unknown")} · ${field?.fresh ? "Fresh" : "Stale"} · ${escapeHtml(liveStateAge(field?.age_seconds))}</small>
    </div>`).join("")}</div>`;
}

function compactJson(value) {
  return JSON.stringify(value ?? {});
}


function controlParameterSummary(parameters) {
  if (!parameters || parameters.length === 0) return "No parameters";
  return parameters.map((item) => {
    if (item.value_type === "boolean") return `${item.name}: on/off`;
    if (item.minimum !== null && item.minimum !== undefined
        && item.maximum !== null && item.maximum !== undefined) {
      return `${item.name}: ${item.minimum}-${item.maximum}`;
    }
    return `${item.name}: ${item.value_type}`;
  }).join(", ");
}

function renderDeviceControlCatalog(catalog, liveState) {
  const operations = catalog?.operations || [];
  if (!operations.length) {
    return '<span class="subtext">No planner-backed control operations are currently matched for this device.</span>';
  }
  const cards = operations.map((item) => {
    const field = item.state_key ? liveState?.fields?.[item.state_key] : null;
    const current = field ? liveStateValue(item.state_key, field.value) : "Not observed";
    const reviewClass = item.reviewed_for_physical_execution ? "ready" : "closed";
    const reviewLabel = item.reviewed_for_physical_execution ? "Reviewed physical profile" : "Plan only";
    const executorLabel = item.executor_implemented
      ? (item.executor_enabled ? "Executor available" : "Provider gate closed")
      : "No executor";

    return `<div class="control-capability-card">
      <div class="control-capability-title"><strong>${escapeHtml(item.label)}</strong><span>${escapeHtml(item.control_type)}</span></div>
      <div class="safe-control-status-row">
        <span class="control-badge ${reviewClass}">${escapeHtml(reviewLabel)}</span>
        <span class="control-badge ${item.executor_implemented ? "ready" : "blocked"}">${escapeHtml(executorLabel)}</span>
      </div>
      <div class="control-capability-meta">
        <span>${escapeHtml(item.operation)}</span>
        <span>${escapeHtml(item.adapter_id)} · ${escapeHtml(item.protocol)}</span>
        <span>Current: ${escapeHtml(current)}</span>
        <span>${escapeHtml(controlParameterSummary(item.parameters))}</span>
      </div>
    </div>`;
  }).join("");
  return `<div class="control-catalog-summary">
    <div class="control-catalog-heading"><strong>${operations.length} available control${operations.length === 1 ? "" : "s"}</strong><small>${catalog.reviewed_profile_count || 0} reviewed for physical execution</small></div>
    <div class="control-catalog-grid">${cards}</div>
    <p class="control-boundary">Capability matching and dry-run planning do not grant write authority. Physical execution still requires a reviewed safe-control profile.</p>
  </div>`;
}

function controlCatalogOptions(catalog) {
  return (catalog?.operations || []).map((item) =>
    `<option value="${escapeHtml(item.operation)}">${escapeHtml(item.label)} · ${escapeHtml(item.adapter_id)}</option>`
  ).join("");
}


function syncDryRunPlannerInputs() {
  const operation = $("planOperation")?.value || "";
  const level = $("planLevel");
  const power = $("planPower");
  if (level) level.disabled = !["media.set_volume", "light.set_brightness"].includes(operation);
  if (power) power.disabled = operation !== "power.set";
}

function renderSafeControlPlan(payload) {
  const readiness = payload?.readiness || {};
  const session = payload?.session || null;
  const plannable = payload?.session_plannable === true;
  const activationReady = readiness.activation_ready === true;
  const identityReady = readiness.identity_ready === true
    && readiness.expected_ip_matches !== false
    && readiness.expected_mac_matches !== false;
  const blockers = readiness.blockers || [];
  const recovery = session?.recovery_commands || [];
  const allowed = session?.allowed_operations || [];
  const errors = payload?.errors || [];
  return `<div class="safe-control-plan">
    <div class="safe-control-status-row">
      <span class="control-badge ${plannable ? "ready" : "blocked"}">${plannable ? "Session plannable" : "Session blocked"}</span>
      <span class="control-badge ${activationReady ? "ready" : "closed"}">${activationReady ? "Activation ready" : "Write gates closed"}</span>
      <span class="control-badge ${identityReady ? "ready" : "blocked"}">${identityReady ? "Identity pinned" : "Identity issue"}</span>
    </div>
    ${session ? `<div class="safe-control-grid">
      <div><span>Baseline to target</span><strong>${escapeHtml(liveStateValue(session.state_key, session.baseline_value))} to ${escapeHtml(liveStateValue(session.state_key, session.target_value))}</strong></div>
      <div><span>Adapter</span><strong>${escapeHtml(session.adapter_id)}</strong></div>
      <div><span>Allowed operations</span><strong>${escapeHtml(allowed.join(", ") || "None")}</strong></div>
      <div><span>Baseline requirements</span><strong>${escapeHtml(compactJson(session.baseline_state))}</strong></div>
    </div>
    <div class="safe-control-recovery"><span>Recovery sequence</span>${recovery.map((item, index) => `<code>${index + 1}. ${escapeHtml(item.operation)} ${escapeHtml(compactJson(item.parameters))}</code>`).join("") || "<code>None</code>"}</div>` : ""}
    ${blockers.length ? `<div class="control-blockers"><span>Current activation blockers</span>${blockers.map((item) => `<small>- ${escapeHtml(item)}</small>`).join("")}</div>` : ""}
    ${errors.length ? `<div class="control-blockers"><span>Planning errors</span>${errors.map((item) => `<small>- ${escapeHtml(item)}</small>`).join("")}</div>` : ""}
  </div>`;
}

function currentOperatorStatus() {
  try {
    return window.iotOperatorStatus?.() || window.iotOperator?.getStatus?.() || state.operatorStatus || {};
  } catch (_) {
    return state.operatorStatus || {};
  }
}

function formatOperatorLease(seconds) {
  const value = Math.max(0, Math.floor(Number(seconds) || 0));
  const minutes = Math.floor(value / 60);
  const remainder = value % 60;
  return minutes > 0 ? `${minutes}m ${String(remainder).padStart(2, "0")}s` : `${remainder}s`;
}

function operatorLeaseSeconds(payload = state.operatorControlReadiness) {
  if (payload?.operator_control_lease_active !== true) return 0;
  if (state.operatorLeaseDeadlineMs) {
    return Math.max(0, Math.ceil((state.operatorLeaseDeadlineMs - Date.now()) / 1000));
  }
  return Math.max(0, Number(payload?.operator_control_lease_remaining_seconds) || 0);
}

function stopOperatorLeaseCountdown() {
  if (state.operatorLeaseTimer) clearInterval(state.operatorLeaseTimer);
  state.operatorLeaseTimer = null;
  state.operatorLeaseDeadlineMs = null;
}

function syncOperatorLeaseCountdown(payload) {
  stopOperatorLeaseCountdown();
  const remaining = Math.max(0, Number(payload?.operator_control_lease_remaining_seconds) || 0);
  if (payload?.operator_control_lease_active !== true || remaining <= 0) return;
  state.operatorLeaseDeadlineMs = Date.now() + (remaining * 1000);
  const tick = () => {
    const seconds = operatorLeaseSeconds(payload);
    const node = $("operatorLeaseCountdown");
    if (node) node.textContent = seconds > 0 ? formatOperatorLease(seconds) : "Expired";
    const badge = $("operatorLeaseBadge");
    if (badge) badge.textContent = seconds > 0 ? `Lease ${formatOperatorLease(seconds)}` : "Lease expired";
    if (state.operatorControlReadiness) {
      state.operatorControlReadiness.operator_control_lease_remaining_seconds = seconds;
      const minimum = Number(state.operatorControlReadiness.operator_control_minimum_action_lease_seconds) || 0;
      if (seconds < minimum) {
        state.operatorControlReadiness.operator_control_lease_action_window_ready = false;
        state.operatorControlReadiness.policy_ready = false;
      }
      if (seconds <= 0) state.operatorControlReadiness.operator_control_lease_active = false;
    }
    updateSafeControlActionState();
    if (seconds > 0) return;
    stopOperatorLeaseCountdown();
  };
  tick();
  state.operatorLeaseTimer = setInterval(tick, 1000);
}

function updateSafeControlActionState() {
  const button = $("executeSafeControlButton");
  const hint = $("safeControlOperatorHint");
  if (!button || !hint) return;
  const profile = state.safeControlProfile;
  const plan = state.safeControlPlan;
  const operator = currentOperatorStatus();
  const policy = operator.policy || {};
  const brokerReadiness = state.operatorControlReadiness;
  let reason = "Plan the reviewed safe-control session first.";
  let ready = false;
  if (!profile) reason = "No reviewed safe-control profile is registered.";
  else if (policy.operator_control_broker_present !== true) reason = "Operator control broker is not loaded by the running backend.";
  else if (policy.operator_control_broker_enabled !== true) reason = "Operator control broker is closed on the appliance.";
  else if (operator.session?.authenticated !== true) reason = "Pair an operator session before physical control.";
  else if (operator.csrf_present !== true) reason = "This tab is missing its operator confirmation state; pair again.";
  else if (!brokerReadiness) reason = "Re-plan to refresh operator-control readiness.";
  else if (brokerReadiness.operator_control_lease_active !== true || operatorLeaseSeconds(brokerReadiness) <= 0) reason = "The root control lease has expired; re-arm the reviewed profile.";
  else if (brokerReadiness.operator_control_lease_action_window_ready !== true) reason = "The root control lease is too close to expiry for a new confirmed action; re-arm the profile.";
  else if (brokerReadiness.policy_ready !== true) reason = "Operator broker/profile/provider/recovery scopes are not ready.";
  else if (!plan) reason = "Plan the reviewed safe-control session first.";
  else if (plan.session_plannable !== true) reason = "The reviewed session is not currently plannable.";
  else if (plan.readiness?.activation_ready !== true) reason = "The exact profile must be root-armed before execution.";
  else {
    ready = true;
    reason = "Ready for prepare + explicit confirmation. Success leaves the device at the target.";
  }
  button.disabled = !ready;
  button.textContent = ready ? "Prepare & execute target" : "Execute reviewed target";
  hint.textContent = reason;
}

function operatorConfirmationMessage(prepared) {
  const recovery = (prepared.recovery_commands || [])
    .map((item, index) => `${index + 1}. ${item.operation} ${compactJson(item.parameters)}`)
    .join("\n") || "None";
  return [
    `Physically control ${prepared.device_name || prepared.device_id}?`,
    "",
    `Operation: ${prepared.operation}`,
    `Current: ${liveStateValue(prepared.state_key, prepared.baseline_value)}`,
    `Target: ${liveStateValue(prepared.state_key, prepared.target_value)}`,
    "",
    "If successful, the device remains at the target.",
    "Recovery is attempted only if execution or verification fails:",
    recovery,
    "",
    "Confirm physical execution?",
  ].join("\n");
}

function updateAreaEditState() {
  const input = $("deviceAreaInput");
  const button = $("saveDeviceAreaButton");
  const hint = $("deviceAreaHint");
  if (!input || !button) return;
  const status = currentOperatorStatus();
  const ready = status?.session?.authenticated === true && status?.csrf_present === true;
  input.disabled = !ready;
  button.disabled = !ready;
  if (hint) hint.textContent = ready
    ? "Area changes update local registry metadata only."
    : "Pair an operator session to assign or clear this area.";
}

window.addEventListener("iot-operator-status", (event) => {
  state.operatorStatus = event.detail || null;
  updateSafeControlActionState();
  updateAreaEditState();
  renderShell();
});

function renderOperatorControlReadiness(payload, operatorStatus, plan, message = "") {
  if (!payload) {
    queueMicrotask(() => syncOperatorLeaseCountdown(null));
    return `<div class="operator-control-readiness">
      <span class="operator-readiness-title">Operator control readiness</span>
      <small>${escapeHtml(message || "Pair an operator session to inspect the server-side broker boundary.")}</small>
      <p class="control-boundary">Read-only readiness status. No physical control request was sent.</p>
    </div>`;
  }
  const sessionReady = operatorStatus?.session?.authenticated === true;
  const csrfReady = operatorStatus?.csrf_present === true;
  const brokerReady = payload.broker_enabled === true;
  const profileReady = payload.profile_allowed === true;
  const credentialReady = payload.control_credential_configured === true;
  const scopeReady = payload.global_control_enabled === true
    && payload.device_scope_allowed === true
    && payload.adapter_scope_allowed === true
    && payload.operation_scope_allowed === true;
  const providerReady = payload.provider_executor_enabled === true;
  const recoveryReady = payload.recovery_scope_ready === true;
  const leaseReady = payload.operator_control_lease_active === true && operatorLeaseSeconds(payload) > 0;
  const leaseWindowReady = payload.operator_control_lease_action_window_ready === true;
  const leaseLabel = leaseReady ? formatOperatorLease(operatorLeaseSeconds(payload)) : "Expired / closed";
  const planReady = plan?.session_plannable === true && plan?.readiness?.activation_ready === true;
  const futureReady = payload.policy_ready === true && leaseReady && leaseWindowReady && sessionReady && csrfReady && planReady;
  const reasons = payload.reasons || [];
  queueMicrotask(() => syncOperatorLeaseCountdown(payload));
  return `<div class="operator-control-readiness">
    <span class="operator-readiness-title">Operator control readiness</span>
    <div class="safe-control-status-row">
      <span class="control-badge ${sessionReady ? "ready" : "blocked"}">${sessionReady ? "Operator paired" : "Pair operator"}</span>
      <span class="control-badge ${csrfReady ? "ready" : "closed"}">${csrfReady ? "This tab confirmed" : "Tab confirmation missing"}</span>
      <span class="control-badge ${brokerReady ? "ready" : "closed"}">${brokerReady ? "Broker enabled" : "Broker off"}</span>
      <span id="operatorLeaseBadge" class="control-badge ${leaseReady ? "ready" : "closed"}">${leaseReady ? `Lease ${leaseLabel}` : "Lease closed"}</span>
      <span class="control-badge ${futureReady ? "ready" : "closed"}">${futureReady ? "Execution prerequisites ready" : "Execution prerequisites closed"}</span>
    </div>
    <div class="safe-control-grid">
      <div><span>Profile scope</span><strong>${profileReady ? "Allowed" : "Blocked"}</strong></div>
      <div><span>Server control credential</span><strong>${credentialReady ? "Configured" : "Not configured"}</strong></div>
      <div><span>Global target scopes</span><strong>${scopeReady ? "Ready" : "Closed"}</strong></div>
      <div><span>Provider gate</span><strong>${providerReady ? "Enabled" : "Closed"}</strong></div>
      <div><span>Recovery operation scope</span><strong>${recoveryReady ? "Ready" : "Closed"}</strong></div>
      <div><span>Root arm lease</span><strong id="operatorLeaseCountdown">${escapeHtml(leaseLabel)}</strong></div>
      <div><span>Prepare safety window</span><strong>${leaseWindowReady ? "Ready" : "Too close to expiry"}</strong></div>
      <div><span>Fresh safe-control plan</span><strong>${planReady ? "Ready" : "Blocked"}</strong></div>
      <div><span>Mutation performed by readiness</span><strong>${payload.mutation_performed === true ? "Unexpected" : "No"}</strong></div>
    </div>
    ${reasons.length ? `<div class="control-blockers"><span>Operator-control blockers</span>${reasons.map((item) => `<small>- ${escapeHtml(item)}</small>`).join("")}</div>` : ""}
    <p class="control-boundary">This readiness panel is read-only. Physical execution still requires prepare + explicit human confirmation.</p>
  </div>`;
}

async function loadOperatorControlReadiness(profileId) {
  const operatorStatus = typeof window.iotOperatorStatus === "function"
    ? window.iotOperatorStatus()
    : currentOperatorStatus();
  if (!operatorStatus?.supported) return {payload: null, operatorStatus, message: "Operator-session support is unavailable."};
  if (operatorStatus?.policy?.operator_sessions_enabled !== true) return {payload: null, operatorStatus, message: "Operator sessions are disabled on the appliance."};
  if (operatorStatus?.secure_context !== true && operatorStatus?.secure !== true) return {payload: null, operatorStatus, message: "HTTPS is required for operator readiness."};
  if (operatorStatus?.session?.authenticated !== true) return {payload: null, operatorStatus, message: "Pair this dashboard to inspect operator-control readiness."};
  const response = await fetch(`/operator/control-session-profiles/${encodeURIComponent(profileId)}/readiness`, {cache: "no-store"});
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.detail || "Operator-control readiness unavailable.");
  return {payload, operatorStatus, message: ""};
}

function cacheLiveState(items) {
  state.liveState = Object.fromEntries((items || []).map((item) => [item.device_id, item]));
}

async function refreshDeviceLiveState(deviceId) {
  const response = await fetch(`/devices/${encodeURIComponent(deviceId)}/live-state`);
  if (!response.ok) return null;
  const payload = await response.json();
  state.liveState[deviceId] = payload;
  await refreshControlReview();
  if (state.selected?.id === deviceId) {
    const output = $("normalizedLiveStateOutput");
    if (output) output.innerHTML = renderNormalizedLiveState(payload);
    const catalogOutput = $("controlCatalogOutput");
    if (catalogOutput) catalogOutput.innerHTML = renderDeviceControlCatalog(state.controlCatalog, payload);
  }
  return payload;
}

async function refreshControlReview() {
  try {
    const [reviewResponse, proposalResponse, contractResponse] = await Promise.all([
      fetch("/control-review-candidates"), fetch("/control-profile-proposals"), fetch("/control-profile-target-contracts")
    ]);
    state.controlReviewQueue = reviewResponse.ok ? await reviewResponse.json() : null;
    state.controlProfileProposals = proposalResponse.ok ? await proposalResponse.json() : null;
    state.controlTargetContracts = contractResponse.ok ? await contractResponse.json() : null;
  } catch {
    state.controlReviewQueue = null;
    state.controlProfileProposals = null;
    state.controlTargetContracts = null;
  }
  renderControlReviewSummary();
}

function controlReviewCandidates(deviceId) {
  return (state.controlReviewQueue?.candidates || []).filter((item) => item.device_id === deviceId);
}

function controlProfileProposal(deviceId, adapterId, operation) {
  return (state.controlProfileProposals?.proposals || []).find((item) =>
    item.device_id === deviceId && item.adapter_id === adapterId && item.operation === operation
  ) || null;
}

function controlTargetContract(proposalId) {
  return (state.controlTargetContracts?.contracts || []).find((item) => item.proposal_id === proposalId) || null;
}

function renderTargetContract(contract) {
  if (!contract) return "";
  const params = (contract.parameters || []).map((item) => {
    const bounds = item.minimum != null || item.maximum != null
      ? ` ${item.minimum ?? ""}?${item.maximum ?? ""}` : "";
    return `${item.name}: ${item.value_type}${bounds}`;
  }).join(", ") || "no parameters";
  const blockers = (contract.blockers || []).join("; ");
  return `<small>Target contract: ${escapeHtml(params)} ? validation_ready=${contract.validation_ready === true}${blockers ? ` ? ${escapeHtml(blockers)}` : ""}</small>`;
}

function controlReviewStatusLabel(item) {
  if (item.review_status === "approved") return "Human approved";
  if (item.review_status === "rejected") return "Human rejected";
  if (item.review_status === "stale") return "Review stale";
  return item.ready_for_review ? "Ready for review" : "Needs evidence";
}

function renderControlReviewCandidates(deviceId) {
  if (!state.controlReviewQueue) return "Review information unavailable.";
  const candidates = controlReviewCandidates(deviceId);
  if (!candidates.length) return "No unregistered controls matched this device.";
  return `<p>Human review records evidence only. Approval never registers a safe-control profile or grants device-control authority.</p>` + candidates.map((item) => {
    const recovery = (item.recovery_commands || []).map((command) => command.operation).join(" ? ") || "none";
    const statusClass = ["approved", "rejected", "stale"].includes(item.review_status) ? item.review_status : (item.ready_for_review ? "ready" : "blocked");
    const note = item.review_note ? `<small>Review note: ${escapeHtml(item.review_note)}</small>` : "";
    const reviewedAt = item.reviewed_at ? `<small>Reviewed: ${escapeHtml(new Date(item.reviewed_at).toLocaleString())}</small>` : "";
    const blockers = item.blockers?.length ? `<div class="control-blockers">${item.blockers.map((value) => `<small>- ${escapeHtml(value)}</small>`).join("")}</div>` : "";
    const proposal = controlProfileProposal(item.device_id, item.adapter_id, item.operation);
    const contract = proposal ? controlTargetContract(proposal.proposal_id) : null;
    const proposalPreview = proposal ? `<div class="control-profile-proposal">
      <small><strong>Structural proposal:</strong> ${escapeHtml(proposal.proposal_id)}</small>
      <small>Target parameter shape: ${escapeHtml((proposal.target_parameter_keys || []).join(", ") || "none")} ? Required state: ${escapeHtml((proposal.required_state_keys || []).join(", ") || "none")}</small>
      ${renderTargetContract(contract)}
      <small class="control-boundary">Preview only ? target_parameters_selected=${proposal.target_parameters_selected === true} ? target_persisted=${contract?.target_persisted === true} ? profile_registered=${proposal.profile_registered === true} ? control_authority_granted=${proposal.control_authority_granted === true}</small>
    </div>` : "";
    return `<div class="control-review-card" data-review-operation="${escapeHtml(item.operation)}">
      <div class="control-review-heading"><strong>${escapeHtml(item.label)}</strong><span class="review-candidate-chip ${statusClass}">${escapeHtml(controlReviewStatusLabel(item))}</span></div>
      <div class="control-review-evidence">
        <small>${escapeHtml(item.adapter_id)} ? ${escapeHtml(item.expected_model || "model unknown")}</small>
        <small>${escapeHtml(item.expected_ip || "IP unavailable")} ? ${escapeHtml(item.expected_mac || "MAC unavailable")}</small>
        <small>State: ${escapeHtml(item.state_key || "none")} from ${escapeHtml(item.state_source || "unavailable")}</small>
        <small>Recovery: ${escapeHtml(recovery)}</small>
      </div>
      ${blockers}${note}${reviewedAt}${proposalPreview}
      <div class="control-review-actions">
        <button type="button" class="secondary review-decision-button" data-review-decision="approved" data-review-device="${escapeHtml(item.device_id)}" data-review-adapter="${escapeHtml(item.adapter_id)}" data-review-operation="${escapeHtml(item.operation)}" ${item.ready_for_review ? "" : "disabled"}>Approve evidence</button>
        <button type="button" class="secondary review-decision-button" data-review-decision="rejected" data-review-device="${escapeHtml(item.device_id)}" data-review-adapter="${escapeHtml(item.adapter_id)}" data-review-operation="${escapeHtml(item.operation)}">Reject</button>
      </div>
      <small class="control-boundary">Review metadata only ? profile_registered=${item.profile_registered === true} ? control_authority_granted=${item.control_authority_granted === true}</small>
    </div>`;
  }).join("");
}

async function recordControlReviewDecision(button) {
  const candidate = (state.controlReviewQueue?.candidates || []).find((item) =>
    item.device_id === button.dataset.reviewDevice
    && item.adapter_id === button.dataset.reviewAdapter
    && item.operation === button.dataset.reviewOperation
  );
  if (!candidate) throw new Error("Refresh review evidence before recording a decision.");
  const decision = button.dataset.reviewDecision;
  const verb = decision === "approved" ? "approve" : "reject";
  if (!window.confirm(`Record a human decision to ${verb} ${candidate.label}? This will not enable device control.`)) return;
  const note = window.prompt("Optional review note:", candidate.review_note || "");
  if (note === null) return;
  if (!window.iotOperator?.recordControlReviewDecision) throw new Error("Operator review support is unavailable.");
  button.disabled = true;
  try {
    await window.iotOperator.recordControlReviewDecision(candidate, decision, note);
    await refreshControlReview();
    const scanStatus = $("scanStatus");
    if (scanStatus) scanStatus.textContent = `Review ${decision}; physical control remains unchanged.`;
  } finally {
    button.disabled = false;
  }
}

function wireControlReviewActions(root) {
  root?.querySelectorAll(".review-decision-button").forEach((button) => {
    button.addEventListener("click", () => recordControlReviewDecision(button).catch((error) => {
      const scanStatus = $("scanStatus");
      if (scanStatus) scanStatus.textContent = String(error?.message || error);
    }));
  });
}

function renderControlReviewSummary() {
  const summary = $("controlReviewSummary");
  const queue = state.controlReviewQueue;
  if (summary) summary.textContent = queue
    ? `${queue.approved_count || 0} approved · ${queue.rejected_count || 0} rejected · ${queue.stale_review_count || 0} stale · ${queue.unreviewed_count || 0} unreviewed · ${queue.blocked_count} need evidence. No review decision enables device control.`
    : "Review information unavailable.";
  const detail = $("controlReviewOutput");
  if (detail && state.selected) {
    detail.innerHTML = renderControlReviewCandidates(state.selected.id);
    wireControlReviewActions(detail);
  }
}

function controlInventoryDevice(deviceId) {
  return (state.controlInventory?.devices || []).find((item) => item.device_id === deviceId) || null;
}

function controlStateSummary(deviceId) {
  const fields = state.liveState[deviceId]?.fields || {};
  const values = [];
  for (const key of ["power.on", "light.brightness", "media.volume", "media.transport_state"]) {
    if (fields[key]) values.push(`${liveStateLabel(key)} ${liveStateValue(key, fields[key].value)}`);
  }
  return values.join(" · ");
}

function renderControlCenter() {
  const root = $("controlDomainCards");
  if (!root) return;
  const inventory = state.controlInventory;
  if (!inventory) {
    root.innerHTML = '<span class="subtext">Control inventory unavailable.</span>';
    return;
  }
  const domainCards = Object.entries(inventory.domain_counts || {}).map(([domain, count]) => {
    const filter = `control_domain:${domain}`;
    const active = state.filter === filter ? " active" : "";
    return `<button type="button" class="control-domain-card${active}" data-control-domain="${escapeHtml(domain)}">
      <span>${escapeHtml(categoryLabel(domain))}</span><strong>${Number(count) || 0}</strong><small>devices</small>
    </button>`;
  });
  const reviewedActive = state.filter === "reviewed_control" ? " active" : "";
  domainCards.push(`<button type="button" class="control-domain-card reviewed${reviewedActive}" data-control-reviewed="true">
    <span>Reviewed</span><strong>${inventory.devices_with_reviewed_control || 0}</strong><small>physical profiles</small>
  </button>`);
  root.innerHTML = domainCards.join("");
  root.querySelectorAll("[data-control-domain]").forEach((button) => {
    button.addEventListener("click", () => {
      state.filter = `control_domain:${button.dataset.controlDomain}`;
      document.querySelectorAll(".filter").forEach((item) => item.classList.remove("active"));
      renderControlCenter();
      renderDevices();
      window.iotShowView?.("devices");
    });
  });
  root.querySelectorAll("[data-control-reviewed]").forEach((button) => {
    button.addEventListener("click", () => {
      state.filter = "reviewed_control";
      document.querySelectorAll(".filter").forEach((item) => item.classList.toggle("active", item.dataset.filter === "reviewed_control"));
      renderControlCenter();
      renderDevices();
      window.iotShowView?.("devices");
    });
  });
}

function renderAreas() {
  const root = $("areaCards");
  if (!root) return;
  const inventory = state.areaInventory;
  if (!inventory) {
    root.innerHTML = '<span class="subtext">Area inventory unavailable.</span>';
    return;
  }
  const cards = (inventory.areas || []).map((area) => {
    const filter = `area:${area.name}`;
    const active = state.filter === filter ? " active" : "";
    return `<button type="button" class="area-card${active}" data-area-name="${escapeHtml(area.name)}">
      <span>${escapeHtml(area.name)}</span><strong>${area.device_count || 0}</strong>
      <small>${area.devices_with_logical_controls || 0} logical · ${area.devices_with_reviewed_control || 0} reviewed</small>
    </button>`;
  });
  const unassignedActive = state.filter === "area_unassigned" ? " active" : "";
  cards.push(`<button type="button" class="area-card unassigned${unassignedActive}" data-area-unassigned="true">
    <span>Unassigned</span><strong>${inventory.unassigned_devices || 0}</strong><small>devices</small>
  </button>`);
  root.innerHTML = cards.join("");
  root.querySelectorAll("[data-area-name]").forEach((button) => {
    button.addEventListener("click", () => {
      state.filter = `area:${button.dataset.areaName}`;
      document.querySelectorAll(".filter").forEach((item) => item.classList.remove("active"));
      renderControlCenter(); renderAreas(); renderDevices();
      window.iotShowView?.("devices");
    });
  });
  root.querySelectorAll("[data-area-unassigned]").forEach((button) => {
    button.addEventListener("click", () => {
      state.filter = "area_unassigned";
      document.querySelectorAll(".filter").forEach((item) => item.classList.remove("active"));
      renderControlCenter(); renderAreas(); renderDevices();
      window.iotShowView?.("devices");
    });
  });
}

function matchesFilter(device) {
  const category = device.category || "unknown";
  if (state.filter === "lan") return (device.ip_addresses || []).length > 0;
  if (state.filter === "ble") return (device.ble_addresses || []).length > 0;
  if (["network", "media", "computer", "unknown"].includes(state.filter)) return category === state.filter;
  if (state.filter === "smart_home") return ["smart_home", "lighting", "climate", "hub", "security"].includes(category);
  if (state.filter === "logical_control") return (state.controlInventory?.devices || []).some((item) => item.device_id === device.id);
  if (state.filter === "reviewed_control") return (state.controlInventory?.devices || []).some((item) => item.device_id === device.id && (item.reviewed_operations || []).length > 0);
  if (state.filter.startsWith("control_domain:")) {
    const domain = state.filter.split(":", 2)[1];
    return (controlInventoryDevice(device.id)?.domains || []).includes(domain);
  }
  if (state.filter.startsWith("area:")) return String(device.area || "") === state.filter.slice(5);
  if (state.filter === "area_unassigned") return !String(device.area || "").trim();
  return true;
}

function matchesSearch(device) {
  if (!state.search) return true;
  const haystack = JSON.stringify(device).toLowerCase() + " " + displayName(device).toLowerCase();
  return haystack.includes(state.search);
}

const sortAccessors = {
  name: (d) => displayName(d).toLowerCase(),
  vendor: (d) => [d.vendor, d.model].filter(Boolean).join(" ").toLowerCase(),
  address: (d) => primaryAddress(d),
  protocols: (d) => protocolLabels(d).length,
  seen: (d) => Date.parse(d.last_seen || "") || 0,
  confidence: (d) => d.confidence || 0,
};

function sortDevices(devices) {
  const {key, dir} = state.sort;
  const get = sortAccessors[key];
  if (!get) return devices;
  return [...devices].sort((a, b) => {
    const x = get(a), y = get(b);
    return (x < y ? -1 : x > y ? 1 : 0) * dir;
  });
}

function syncSortHeaders() {
  document.querySelectorAll(".sort-button").forEach((button) => {
    const active = state.sort.key === button.dataset.sort;
    button.parentElement.setAttribute("aria-sort", active ? (state.sort.dir === 1 ? "ascending" : "descending") : "none");
  });
}

function syncFilterButtons() {
  document.querySelectorAll(".filter").forEach((button) => {
    button.setAttribute("aria-pressed", button.classList.contains("active") ? "true" : "false");
  });
}

function renderDevices() {
  const visible = sortDevices(state.devices.filter((d) => matchesFilter(d) && matchesSearch(d)));
  els.visible.textContent = visible.length;
  els.empty.classList.toggle("hidden", visible.length !== 0);
  els.empty.textContent = state.devices.length === 0
    ? "No devices discovered yet. Run a scan to populate the registry."
    : "No devices match this view. Clear the search or pick another filter.";
  els.rows.innerHTML = visible.map(deviceRow).join("");
  els.rows.querySelectorAll("tr[data-id]").forEach((row) => {
    row.addEventListener("click", () => showDevice(row.dataset.id));
    row.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        showDevice(row.dataset.id);
      }
    });
  });
  syncSortHeaders();
  syncFilterButtons();
}

function deviceRow(device) {
  const name = escapeHtml(displayName(device));
  const vendorModel = [device.vendor, device.model].filter(Boolean).join(" · ") || "Unknown";
  const address = escapeHtml(primaryAddress(device));
  const protocols = protocolLabels(device).map((p) => `<span class="chip">${escapeHtml(p)}</span>`).join("");
  const confidence = Math.round((device.confidence || 0) * 100);
  const secondary = [categoryLabel(device.category), device.device_type].filter(Boolean).join(" · ");
  const controlItem = controlInventoryDevice(device.id);
  const controlBadges = (controlItem?.domains || []).map((domain) => `<span class="chip control-domain-chip">${escapeHtml(categoryLabel(domain))}</span>`);
  if ((controlItem?.reviewed_operations || []).length) controlBadges.push('<span class="chip reviewed-control-chip">Reviewed</span>');
  if (device.area) controlBadges.unshift(`<span class="chip area-chip">${escapeHtml(device.area)}</span>`);
  const currentControlState = controlStateSummary(device.id);
  const recency = recencyState(device);
  return `<tr data-id="${escapeHtml(device.id)}" tabindex="0" role="button" aria-label="Open ${name}">
    <td><span class="device-name">${name}</span><span class="subtext">${escapeHtml(secondary)}</span>${controlBadges.length ? `<div class="chips row-control-chips">${controlBadges.join("")}</div>` : ""}${currentControlState ? `<span class="subtext control-state-summary">${escapeHtml(currentControlState)}</span>` : ""}</td>
    <td>${escapeHtml(vendorModel)}</td>
    <td>${address}</td>
    <td><div class="chips">${protocols || '<span class="chip">unknown</span>'}</div></td>
    <td><span class="device-name"><i class="seen-dot ${escapeHtml(recency.label.toLowerCase())}" aria-hidden="true"></i>${escapeHtml(recency.label)}</span><span class="subtext">Seen ${escapeHtml(recency.age)}</span></td>
    <td><div class="confidence"><div class="confidence-track"><i class="${confidence < 50 ? "low" : ""}" style="width:${confidence}%"></i></div><span>${confidence}%</span></div></td>
  </tr>`;
}

function renderStats(stats) {
  state.stats = stats || {};
  $("deviceCount").textContent = stats.devices ?? 0;
  $("ipCount").textContent = stats.with_ip ?? 0;
  $("bleCount").textContent = stats.with_ble ?? 0;
  $("multiCount").textContent = stats.multi_source ?? 0;
  $("classifiedCount").textContent = state.devices.filter((d) => d.category && d.category !== "unknown").length;
  $("candidateCount").textContent = state.candidates.length;
  $("observationCount").textContent = stats.observations ?? 0;
  $("logicalControlCount").textContent = state.controlInventory?.devices_with_logical_controls ?? 0;
  $("reviewedControlCount").textContent = state.controlInventory?.devices_with_reviewed_control ?? 0;
  $("areaCount").textContent = state.areaInventory?.area_count ?? 0;
  $("unassignedAreaCount").textContent = state.areaInventory?.unassigned_devices ?? 0;
  renderShell();
}

// ---- App shell: sidebar, Home hero and status chips --------------------
function setText(id, value) {
  const node = $(id);
  if (node && node.textContent !== String(value)) node.textContent = String(value);
}

function setCallout(id, value, tone = "") {
  const node = $(id);
  if (!node) return;
  node.textContent = value;
  node.classList.remove("good", "warm", "bad", "accent");
  if (tone) node.classList.add(tone);
}

function relativeTime(timestamp) {
  const ms = Date.parse(timestamp || "");
  if (!ms) return "just now";
  const minutes = Math.round((Date.now() - ms) / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} hr ago`;
  return `${Math.round(hours / 24)} d ago`;
}

function operatorHeroState() {
  const status = state.operatorStatus;
  if (!status?.supported) return ["UNAVAILABLE", ""];
  if (status.policy?.operator_sessions_enabled !== true) return ["OFF", ""];
  if (!status.secure) return ["HTTPS NEEDED", "warm"];
  if (status.session?.authenticated === true) return ["PAIRED", "good"];
  return ["LOCKED", "accent"];
}

function homeChip({icon, title, detail = "", tone = "", view = ""}) {
  const tag = view ? "button" : "div";
  const attrs = view ? ` type="button" data-chip-view="${escapeHtml(view)}"` : "";
  return `<${tag} class="status-chip ${tone}"${attrs}><svg aria-hidden="true"><use href="#i-${icon}"/></svg><span><strong>${escapeHtml(title)}</strong>${detail ? `<small>${escapeHtml(detail)}</small>` : ""}</span>${view ? '<svg class="chip-chevron" aria-hidden="true"><use href="#i-chevron"/></svg>' : ""}</${tag}>`;
}

// ---- Home photo: optional local picture with pins on doors and windows --
function heroPinStatus(spot) {
  if (spot.device_id) {
    const device = state.devices.find((item) => item.id === spot.device_id);
    return device ? [displayName(device), "good", "device"] : ["Device not found", "muted", ""];
  }
  if (spot.area) {
    const wanted = spot.area.toLowerCase();
    const area = (state.areaInventory?.areas || []).find((item) => String(item.name || "").toLowerCase() === wanted);
    if (area) {
      const count = area.device_count || 0;
      return [`${count} ${count === 1 ? "device" : "devices"}`, count ? "good" : "muted", "area"];
    }
    return ["No devices yet", "muted", ""];
  }
  return ["Not linked", "muted", ""];
}

function renderHomeHero() {
  const hero = state.homeHero;
  const block = $("heroBlock");
  const frame = $("heroPhotoFrame");
  const pins = $("heroPins");
  if (!block || !frame || !pins) return;
  const usePhoto = Boolean(hero?.photo_url) && !state.homePhotoFailed;
  block.classList.toggle("has-photo", usePhoto);
  frame.hidden = !usePhoto;
  if (!usePhoto) { pins.innerHTML = ""; return; }
  const photo = $("heroPhoto");
  if (photo.getAttribute("src") !== hero.photo_url) photo.setAttribute("src", hero.photo_url);
  const markup = (hero.hotspots || []).map((spot) => {
    const [value, tone, target] = heroPinStatus(spot);
    const data = target === "device"
      ? ` data-pin-device="${escapeHtml(spot.device_id)}"`
      : target === "area" ? ` data-pin-area="${escapeHtml(spot.area)}"` : " disabled";
    return `<button type="button" class="hero-pin" style="--x:${Number(spot.x)}%;--y:${Number(spot.y)}%"${data}>
      <span class="pin-card"><strong class="pin-value ${tone}">${escapeHtml(value)}</strong><span class="pin-label">${escapeHtml(spot.label)}</span></span>
      <span class="pin-stem" aria-hidden="true"></span><span class="pin-dot" aria-hidden="true"></span>
    </button>`;
  }).join("");
  if (pins.dataset.markup !== markup) { pins.innerHTML = markup; pins.dataset.markup = markup; }
}

async function loadHomeHero() {
  try {
    const response = await fetch("/api/home/hero");
    state.homeHero = response.ok ? await response.json() : null;
  } catch {
    state.homeHero = null;
  }
  renderHomeHero();
}

$("heroPhoto")?.addEventListener("error", () => { state.homePhotoFailed = true; renderHomeHero(); });
$("heroPins")?.addEventListener("click", (event) => {
  const pin = event.target.closest(".hero-pin");
  if (!pin || pin.disabled) return;
  if (pin.dataset.pinDevice) { showDevice(pin.dataset.pinDevice); return; }
  const wanted = (pin.dataset.pinArea || "").toLowerCase();
  const area = (state.areaInventory?.areas || []).find((item) => String(item.name || "").toLowerCase() === wanted);
  if (!area) return;
  state.filter = `area:${area.name}`;
  document.querySelectorAll(".filter").forEach((item) => item.classList.remove("active"));
  renderControlCenter(); renderAreas(); renderDevices();
  window.iotShowView?.("devices");
});

function renderShell() {
  const stats = state.stats || {};
  const known = stats.devices ?? state.devices.length;
  const lan = stats.with_ip ?? 0;
  const ble = stats.with_ble ?? 0;
  const classified = state.devices.filter((d) => d.category && d.category !== "unknown").length;
  const areas = state.areaInventory?.area_count ?? 0;
  const unassigned = state.areaInventory?.unassigned_devices ?? 0;
  const logical = state.controlInventory?.devices_with_logical_controls ?? 0;
  const reviewed = state.controlInventory?.devices_with_reviewed_control ?? 0;

  setText("sideDeviceCount", known);
  setText("sideDeviceSub", `devices · LAN ${lan} · BLE ${ble}`);
  setText("sideDate", new Date().toLocaleDateString([], {weekday: "long", month: "long", day: "numeric"}));

  setText("navHomeStatus", state.live ? "Live · discovery running" : "Offline · reconnecting");
  setText("navDevicesStatus", `${known} known · ${classified} classified`);
  setText("navAreasStatus", `${areas} ${areas === 1 ? "area" : "areas"} · ${unassigned} unassigned`);
  setText("navCenterStatus", `${logical} logical · ${reviewed} reviewed`);
  if (state.lastActivity) setText("navActivityStatus", `${state.lastActivity.title} · ${relativeTime(state.lastActivity.timestamp)}`);

  setCallout("heroLive", state.live ? "LIVE" : "OFFLINE", state.live ? "good" : "bad");
  const [operatorLabel, operatorTone] = operatorHeroState();
  setCallout("heroOperator", operatorLabel, operatorTone);
  setCallout("heroKnown", `${known}`, "");
  setCallout("heroLan", `${lan} ONLINE`, lan ? "good" : "");
  setCallout("heroBle", `${ble} NEARBY`, "accent");
  const share = known ? Math.round((classified / known) * 100) : 0;
  setCallout("heroClassified", `${share}%`, share >= 75 ? "good" : "warm");
  renderHomeHero();

  const problems = [...(els.activity?.children || [])].filter((node) => node.dataset.kind === "problem").length;
  setText("homeSummary", !state.live
    ? "The live event stream is reconnecting"
    : problems
      ? `${problems} discovery ${problems === 1 ? "problem" : "problems"} in recent activity`
      : "Everything is online and discovering");

  const chips = [];
  if (state.storage) {
    const info = state.storage;
    const warnings = info.warnings || [];
    chips.push(homeChip({
      icon: warnings.length ? "alert" : "db",
      title: warnings.length ? "Storage needs attention" : `${(info.disk_free_bytes / (1024 ** 3)).toFixed(1)} GB free`,
      detail: warnings.length ? warnings[0] : `${(info.database_bytes / (1024 * 1024)).toFixed(1)} MB database`,
      tone: warnings.length ? "warm" : "",
      view: "devices",
    }));
  }
  if (unassigned) chips.push(homeChip({icon: "pin", title: `${unassigned} without an area`, detail: "Assign rooms", tone: "warm", view: "areas"}));
  if (state.lastActivity) chips.push(homeChip({icon: "bell", title: state.lastActivity.title, detail: relativeTime(state.lastActivity.timestamp), tone: state.lastActivity.kind === "problem" ? "bad" : "accent", view: "activity"}));
  const chipRoot = $("homeChips");
  const chipHtml = chips.join("");
  if (chipRoot && chipRoot.innerHTML !== chipHtml) chipRoot.innerHTML = chipHtml;
}

document.getElementById("homeChips")?.addEventListener("click", (event) => {
  const chip = event.target.closest("[data-chip-view]");
  if (chip) window.iotShowView?.(chip.dataset.chipView);
});

async function refresh() {
  refreshStorage();
  const [devicesRes, statsRes, candidatesRes, liveStateRes, inventoryRes, areasRes, reviewRes, proposalRes, contractRes] = await Promise.all([
    fetch("/devices"), fetch("/stats"), fetch("/identity-candidates"), fetch("/live-state"), fetch("/control-inventory"), fetch("/areas"), fetch("/control-review-candidates"), fetch("/control-profile-proposals"), fetch("/control-profile-target-contracts")
  ]);
  state.devices = await devicesRes.json();
  state.candidates = await candidatesRes.json();
  if (liveStateRes.ok) cacheLiveState(await liveStateRes.json());
  state.controlInventory = inventoryRes.ok ? await inventoryRes.json() : null;
  state.areaInventory = areasRes.ok ? await areasRes.json() : null;
  state.controlReviewQueue = reviewRes.ok ? await reviewRes.json() : null;
  state.controlProfileProposals = proposalRes.ok ? await proposalRes.json() : null;
  state.controlTargetContracts = contractRes.ok ? await contractRes.json() : null;
  renderControlReviewSummary();
  renderStats(await statsRes.json());
  renderControlCenter();
  renderAreas();
  renderDevices();
}

async function refreshStorage() {
  const summary = $("storageSummary");
  const warning = $("storageWarning");
  if (!summary || !warning) return;
  try {
    const response = await fetch("/storage");
    if (!response.ok) throw new Error("Storage status unavailable");
    const info = await response.json();
    state.storage = info;
    renderShell();
    const mb = (bytes) => (bytes / (1024 * 1024)).toFixed(1);
    summary.textContent = `${info.retention_enabled ? `${info.raw_retention_days}-day detail retention` : "Retention disabled"} · ${info.summary_retention_days}-day summaries · ${mb(info.database_bytes)} MB database · ${(info.disk_free_bytes / (1024 ** 3)).toFixed(1)} GB free. ${info.summarized_observations.toLocaleString()} older observations summarized. Cleanup: ${info.last_cleanup_at ? new Date(info.last_cleanup_at).toLocaleString() : "awaiting first run"}.`;
    warning.textContent = (info.warnings || []).join(" ");
  } catch {
    summary.textContent = "Storage status unavailable.";
    warning.textContent = "";
  }
}

function eventText(event) {
  const p = event.payload || {};
  if (event.type === "scan.started") return [`Scan started`, `${p.trigger || "manual"} · ${(p.sources || []).join(", ")}`];
  if (event.type === "scan.source_completed") return [`${p.source} complete`, `${p.count ?? 0} observations`];
  if (event.type === "scan.source_failed") return [`${p.source} failed`, p.error || "adapter error"];
  if (event.type === "scan.completed") return [`Scan complete`, `${p.observations ?? 0} observations · ${p.device_count ?? 0} devices · ${p.new_devices ?? 0} new`];
  if (event.type === "state.updated") return ["Live state updated", `${p.source || "adapter"} · ${p.device_id || "device"}`];
  if (event.type === "state.refresh_started") return ["Live state refresh", `${p.provider || "provider"} · ${p.trigger || "automatic"}`];
  if (event.type === "state.refresh_completed") return ["Live state refreshed", `${p.provider || "provider"} · ${p.updated ?? 0} devices`];
  if (event.type === "registry.cleared") return ["Registry cleared", "Persistent device data reset"];
  if (event.type === "service.started") return ["Service online", `v${p.version || ""}`];
  if (event.type === "scan.loop_error") return ["Background scan error", p.error || "unknown error"];
  return [event.type, ""];
}

const ACTIVITY_KINDS = [
  ["all", "All", "bell"],
  ["scan", "Scans", "scan"],
  ["state", "Live state", "bulb"],
  ["system", "Service", "devices"],
  ["problem", "Problems", "alert"],
];

function activityKind(type) {
  if (type.includes("failed") || type.includes("error")) return "problem";
  if (type.startsWith("scan.")) return "scan";
  if (type.startsWith("state.")) return "state";
  return "system";
}

function addActivity(event, prepend = true) {
  if (!event || event.type === "snapshot") return;
  const [title, detail] = eventText(event);
  const kind = activityKind(event.type);
  const bad = kind === "problem";
  const good = event.type === "scan.completed" || event.type === "service.started";
  const node = document.createElement("div");
  node.className = `activity-item ${bad ? "bad" : good ? "good" : ""}`;
  node.dataset.kind = kind;
  const stamp = event.timestamp ? new Date(event.timestamp).toLocaleTimeString([], {hour: "numeric", minute: "2-digit", second: "2-digit"}) : "now";
  node.innerHTML = `<i class="activity-dot" aria-hidden="true"></i><div class="activity-body"><strong>${escapeHtml(title)}</strong><span>${escapeHtml(detail)}</span></div><time>${escapeHtml(stamp)}</time>`;
  prepend ? els.activity.prepend(node) : els.activity.append(node);
  while (els.activity.children.length > 40) els.activity.lastElementChild.remove();
  if (prepend || !state.lastActivity) state.lastActivity = {title, kind, timestamp: event.timestamp || new Date().toISOString()};
  renderActivityFilters();
  renderShell();
}

function renderActivityFilters() {
  const root = $("activityFilters");
  if (!root) return;
  const items = [...els.activity.children];
  const counts = {all: items.length};
  for (const item of items) counts[item.dataset.kind] = (counts[item.dataset.kind] || 0) + 1;
  root.innerHTML = ACTIVITY_KINDS.map(([kind, label, icon]) => `<button type="button" class="timeline-filter kind-${kind}${state.activityFilter === kind ? " active" : ""}" data-activity-kind="${kind}" aria-pressed="${state.activityFilter === kind}">
    <svg aria-hidden="true"><use href="#i-${icon}"/></svg><span>${label}</span><small>${counts[kind] || 0}</small>
  </button>`).join("");
  els.activity.dataset.kind = state.activityFilter;
  setText("activitySummary", `${items.length} recent ${items.length === 1 ? "event" : "events"} from discovery and live state`);
}

document.getElementById("activityFilters")?.addEventListener("click", (event) => {
  const button = event.target.closest("[data-activity-kind]");
  if (!button) return;
  state.activityFilter = button.dataset.activityKind;
  renderActivityFilters();
});

function setLive(online, label) {
  state.live = online;
  els.live.classList.toggle("online", online);
  els.live.classList.toggle("offline", !online);
  els.live.querySelector("span").textContent = label;
  renderShell();
}

function connectEvents() {
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const socket = new WebSocket(`${scheme}://${location.host}/ws/events`);
  state.socket = socket;
  socket.addEventListener("open", () => setLive(true, "Live"));
  socket.addEventListener("close", () => {
    setLive(false, "Reconnecting");
    setTimeout(connectEvents, 2000);
  });
  socket.addEventListener("error", () => setLive(false, "Connection issue"));
  socket.addEventListener("message", async (message) => {
    const event = JSON.parse(message.data);
    if (event.type === "snapshot") {
      state.devices = event.payload.devices || [];
      cacheLiveState(event.payload.live_state || []);
      renderStats(event.payload.stats || {});
      renderDevices();
      return;
    }
    addActivity(event);
    if (event.type === "state.updated" && event.payload?.device_id && event.payload?.state) {
      state.liveState[event.payload.device_id] = event.payload.state;
      if (state.selected?.id === event.payload.device_id) {
        const output = $("normalizedLiveStateOutput");
        if (output) output.innerHTML = renderNormalizedLiveState(event.payload.state);
      }
    }
    if (event.type === "state.refresh_completed") {
      try {
        const response = await fetch("/live-state");
        if (response.ok) cacheLiveState(await response.json());
        if (state.selected?.id) {
          const output = $("normalizedLiveStateOutput");
          if (output) output.innerHTML = renderNormalizedLiveState(state.liveState[state.selected.id]);
        }
      } catch (_) {}
    }
    if (event.type === "registry.cleared") state.liveState = {};
    if (event.type === "scan.started") els.scanStatus.textContent = "Scanning…";
    if (event.type === "scan.completed") {
      els.scanStatus.textContent = "Updated just now";
      await refresh();
    }
  });
}

async function manualScan() {
  els.scan.disabled = true;
  els.scan.textContent = "Scanning…";
  els.scanStatus.textContent = "Manual scan running";
  try {
    const response = await fetch("/discover", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({timeout: 3}),
    });
    if (!response.ok) throw new Error(await response.text());
    const result = await response.json();
    state.devices = result.devices || [];
    renderStats(result.stats || {});
    renderDevices();
    els.scanStatus.textContent = `${result.observations || 0} observations`;
  } catch (error) {
    els.scanStatus.textContent = "Scan failed";
    addActivity({type: "scan.loop_error", payload: {error: String(error)}, timestamp: new Date().toISOString()});
  } finally {
    els.scan.disabled = false;
    els.scan.textContent = "Scan now";
  }
}

function lines(values) {
  if (!values || values.length === 0) return "—";
  return values.map(escapeHtml).join("<br>");
}

async function showDevice(id) {
  await refreshControlReview();
  const device = state.devices.find((item) => item.id === id);
  if (!device) return;
  state.selected = device;
  els.detailName.textContent = displayName(device);
  els.detailId.textContent = device.id;
  let history = [];
  let contract = null;
  let policy = null;
  let kasaCredentialStatus = null;
  let controlProfiles = [];
  let controlCatalog = null;
  let normalizedLiveState = state.liveState[id] || null;
  try {
    const [historyResponse, contractResponse, policyResponse, kasaCredentialResponse, liveStateResponse, controlProfilesResponse, controlCatalogResponse] = await Promise.all([
      fetch(`/devices/${encodeURIComponent(id)}/observations?limit=12`),
      fetch(`/devices/${encodeURIComponent(id)}/capability-contract`),
      fetch("/control-policy"),
      fetch("/kasa-credential-status"),
      fetch(`/devices/${encodeURIComponent(id)}/live-state`),
      fetch("/control-session-profiles"),
      fetch(`/devices/${encodeURIComponent(id)}/control-catalog`),
    ]);
    if (historyResponse.ok) history = await historyResponse.json();
    if (contractResponse.ok) contract = await contractResponse.json();
    if (policyResponse.ok) policy = await policyResponse.json();
    if (kasaCredentialResponse.ok) kasaCredentialStatus = await kasaCredentialResponse.json();
    if (controlProfilesResponse.ok) controlProfiles = await controlProfilesResponse.json();
    if (controlCatalogResponse.ok) controlCatalog = await controlCatalogResponse.json();
    if (liveStateResponse.ok) {
      normalizedLiveState = await liveStateResponse.json();
      state.liveState[id] = normalizedLiveState;
    }
  } catch (_) {}

  const matches = state.candidates
    .filter((c) => c.left_device_id === id || c.right_device_id === id)
    .map((c) => {
      const other = c.left_device_id === id ? c.right_name : c.left_name;
      const evidence = (c.evidence || []).join(", ");
      return `${other} | ${Math.round((c.confidence || 0) * 100)}% | ${evidence}`;
    });

  const services = (device.services || []).map((s) => s.service_type).filter(Boolean);
  const recency = recencyState(device);
  const adapters = (contract?.adapters || []).map((a) => `${a.title} | ${a.status} | ${(a.operations || []).join(", ")}`);
  const normalizedCapabilities = (contract?.capabilities || []).map((c) => `${c.title} | ${c.status} | ${Math.round((c.confidence || 0) * 100)}%`);
  const writesEnabled = policy?.enabled === true;
  const readiness = contract?.writable && writesEnabled
    ? "Writable adapter available and policy enabled"
    : writesEnabled
      ? "Write policy enabled; no writable adapter available"
      : "Writes disabled by policy";
  const hasUpnpAv = (contract?.adapters || []).some((a) => a.id === "upnp-av");
  const hasKasa = (contract?.adapters || []).some((a) => a.id === "kasa-local");
  const kasaReady = hasKasa && kasaCredentialStatus?.configured === true;
  const kasaCredentialSummary = !hasKasa
    ? "Not a Kasa device"
    : kasaReady
      ? `Configured via ${kasaCredentialStatus.source}`
      : "Credentials not configured";
  const safeProfile = controlProfiles.find((profile) => profile.device_id === id) || null;
  const areaNames = (state.areaInventory?.areas || []).map((item) => item.name);
  const areaOptions = areaNames.map((name) => `<option value="${escapeHtml(name)}"></option>`).join("");
  const plannerOperations = controlCatalog?.operations || [];
  const plannerOptions = controlCatalogOptions(controlCatalog);
  stopOperatorLeaseCountdown();
  state.controlCatalog = controlCatalog;
  state.safeControlProfile = safeProfile;
  state.safeControlPlan = null;
  state.operatorControlReadiness = null;
  const safeControlSummary = safeProfile
    ? `<div class="safe-control-intro"><strong>${escapeHtml(safeProfile.display_name)}</strong><span>${escapeHtml(safeProfile.operation)} ${escapeHtml(compactJson(safeProfile.target_parameters))}</span><small>Pinned: ${escapeHtml(safeProfile.expected_model || "model")}, ${escapeHtml(safeProfile.expected_ip || "IP")}, ${escapeHtml(safeProfile.expected_mac || "MAC")}</small><div class="safe-control-actions"><button id="planSafeControlButton" class="secondary">Plan safe-control session</button><button id="executeSafeControlButton" class="secondary operator-control-action" disabled>Execute reviewed target</button></div><small id="safeControlOperatorHint" class="safe-control-operator-hint">Plan the reviewed safe-control session first.</small><div id="safeControlOutput" class="safe-control-output">Not planned</div></div>`
    : '<span class="subtext">No reviewed safe-control profile is registered for this device.</span>';
  const protocolCount = protocolLabels(device).length;
  const detailHero = `<div class="detail-hero">
    <div class="detail-stat"><strong>${Math.round((device.confidence || 0) * 100)}%</strong><span>Confidence</span></div>
    <div class="detail-stat"><strong>${protocolCount}</strong><span>${protocolCount === 1 ? "Protocol" : "Protocols"}</span></div>
    <div class="detail-stat"><strong class="recency-${escapeHtml(recency.label.toLowerCase())}">${escapeHtml(recency.label)}</strong><span>Seen ${escapeHtml(recency.age)}</span></div>
    <div class="detail-stat"><strong>${escapeHtml(primaryAddress(device) || "—")}</strong><span>${escapeHtml(categoryLabel(device.category))}</span></div>
  </div>`;
  els.detail.innerHTML = `${detailHero}<div class="detail-grid">
    <div class="detail-card"><label>Vendor</label><div>${escapeHtml(device.vendor || "Unknown")}</div></div>
    <div class="detail-card"><label>Category</label><div>${escapeHtml(categoryLabel(device.category))} · ${Math.round((device.category_confidence || 0) * 100)}%</div></div>
    <div class="detail-card area-detail-card"><label>Area</label><div><strong id="deviceAreaCurrent">${escapeHtml(device.area || "Unassigned")}</strong><div class="area-edit-row"><input id="deviceAreaInput" list="deviceAreaOptions" maxlength="80" value="${escapeHtml(device.area || "")}" placeholder="Room or zone"><datalist id="deviceAreaOptions">${areaOptions}</datalist><button id="saveDeviceAreaButton" class="secondary" type="button">Save area</button></div><small id="deviceAreaHint" class="subtext">Pair an operator session to assign or clear this area.</small></div></div>
    <div class="detail-card"><label>Observation recency</label><div>${escapeHtml(recency.label)} · Seen ${escapeHtml(recency.age)}</div></div>
    <div class="detail-card"><label>Model / Type</label><div>${escapeHtml([device.model, device.device_type].filter(Boolean).join(" · ") || "Unknown")}</div></div>
    <div class="detail-card"><label>IP addresses</label><div>${lines(device.ip_addresses)}</div></div>
    <div class="detail-card"><label>MAC / BLE</label><div>${lines([...(device.mac_addresses || []), ...(device.ble_addresses || [])])}</div></div>
    <div class="detail-card detail-wide"><label>Classification evidence</label><div>${lines(device.category_evidence)}</div></div>
    <div class="detail-card detail-wide"><label>Possible identity matches</label><div>${lines(matches)}</div></div>
    <div class="detail-card"><label>Control readiness</label><div>${escapeHtml(readiness)}</div></div>
    <div class="detail-card"><label>Matched adapters</label><div>${lines(adapters)}</div></div>
    <div class="detail-card detail-wide"><label>Normalized capability contract</label><div>${lines(normalizedCapabilities)}</div></div>
    <div class="detail-card detail-wide"><label>Normalized live state</label><div id="normalizedLiveStateOutput">${renderNormalizedLiveState(normalizedLiveState)}</div></div>
    <div class="detail-card detail-wide control-catalog-card"><label>Available controls</label><div id="controlCatalogOutput">${renderDeviceControlCatalog(controlCatalog, normalizedLiveState)}</div></div>
    <div class="detail-card detail-wide"><label>Control review</label><div id="controlReviewOutput">${renderControlReviewCandidates(device.id)}</div></div>
    <div class="detail-card detail-wide"><label>Adapter verification</label><div><button id="probeAdaptersButton" class="secondary">Probe adapters (read-only)</button><pre id="adapterProbeOutput">Not run</pre></div></div>
    <div class="detail-card detail-wide"><label>Live adapter state</label><div><button id="readUpnpStateButton" class="secondary" ${hasUpnpAv ? "" : "disabled"}>Read UPnP AV state</button><pre id="upnpStateOutput">Not read</pre></div></div>
    <div class="detail-card detail-wide"><label>Kasa read-state readiness</label><div><div>${escapeHtml(kasaCredentialSummary)}</div><button id="readKasaStateButton" class="secondary" ${kasaReady ? "" : "disabled"}>Read Kasa state</button><div id="kasaStateOutput" class="kasa-state-output">${hasKasa ? (kasaReady ? "Not read" : "Credentials not configured. Use the appliance credential installer when ready.") : "Not applicable"}</div></div></div>
    <div class="detail-card detail-wide"><label>Command planner (dry-run only)</label><div><select id="planOperation">${plannerOptions}</select> <input id="planLevel" type="number" min="0" max="100" value="50" aria-label="Level"> <select id="planPower" aria-label="Power"><option value="true">On</option><option value="false">Off</option></select> <button id="planCommandButton" class="secondary" ${plannerOperations.length ? "" : "disabled"}>Plan command</button><pre id="commandPlanOutput">${plannerOperations.length ? "No command planned" : "No planner-backed control operations matched"}</pre></div></div>
    <div class="detail-card detail-wide safe-control-card"><label>Safe control</label><div>${safeControlSummary}<p class="control-boundary">Physical execution requires a paired operator session, a fresh reviewed plan, server-side one-time confirmation, and prior root arming of the exact profile. Control credentials and internal grants never enter the browser.</p></div></div>
    <div class="detail-card detail-wide"><label>Discovery capabilities</label><div>${lines(device.capabilities)}</div></div>
    <div class="detail-card detail-wide"><label>Services</label><div>${lines(services)}</div></div>
    <div class="detail-card detail-wide"><label>Recent evidence</label><pre>${escapeHtml(JSON.stringify(history.slice(0, 6), null, 2))}</pre></div>
  </div>`;
  syncDryRunPlannerInputs();
  const planOperationSelect = $("planOperation");
  if (planOperationSelect) planOperationSelect.addEventListener("change", syncDryRunPlannerInputs);
  updateAreaEditState();
  const saveAreaButton = $("saveDeviceAreaButton");
  if (saveAreaButton) {
    saveAreaButton.addEventListener("click", async () => {
      const input = $("deviceAreaInput");
      const hint = $("deviceAreaHint");
      saveAreaButton.disabled = true;
      saveAreaButton.textContent = "Saving...";
      try {
        const operator = window.iotOperator;
        if (!operator?.setDeviceArea) throw new Error("Operator metadata module is not available.");
        await operator.refreshStatus();
        const result = await operator.setDeviceArea(id, input?.value || "");
        const current = $("deviceAreaCurrent");
        if (current) current.textContent = result.area || "Unassigned";
        if (input) input.value = result.area || "";
        const local = state.devices.find((item) => item.id === id);
        if (local) local.area = result.area || null;
        if (hint) hint.textContent = "Area saved to the local registry.";
        await refresh();
      } catch (error) {
        if (hint) hint.textContent = String(error?.message || error);
      } finally {
        saveAreaButton.textContent = "Save area";
        updateAreaEditState();
      }
    });
  }
  const probeButton = $("probeAdaptersButton");
  if (probeButton) {
    probeButton.addEventListener("click", async () => {
      probeButton.disabled = true;
      probeButton.textContent = "Probing...";
      const output = $("adapterProbeOutput");
      try {
        const response = await fetch(`/devices/${encodeURIComponent(id)}/probe-adapters`, {method: "POST"});
        if (!response.ok) throw new Error(await response.text());
        const result = await response.json();
        output.textContent = JSON.stringify(result, null, 2);
      } catch (error) {
        output.textContent = String(error);
      } finally {
        probeButton.disabled = false;
        probeButton.textContent = "Probe adapters (read-only)";
      }
    });
  }
  const stateButton = $("readUpnpStateButton");
  if (stateButton && hasUpnpAv) {
    stateButton.addEventListener("click", async () => {
      stateButton.disabled = true;
      stateButton.textContent = "Reading...";
      const output = $("upnpStateOutput");
      try {
        const response = await fetch(`/devices/${encodeURIComponent(id)}/adapters/upnp-av/state`);
        if (!response.ok) throw new Error(await response.text());
        output.textContent = JSON.stringify(await response.json(), null, 2);
        await refreshDeviceLiveState(id);
      } catch (error) {
        output.textContent = String(error);
      } finally {
        stateButton.disabled = false;
        stateButton.textContent = "Read UPnP AV state";
      }
    });
  }
  const kasaStateButton = $("readKasaStateButton");
  if (kasaStateButton && kasaReady) {
    kasaStateButton.addEventListener("click", async () => {
      kasaStateButton.disabled = true;
      kasaStateButton.textContent = "Reading...";
      const output = $("kasaStateOutput");
      try {
        const response = await fetch(`/devices/${encodeURIComponent(id)}/kasa-state`);
        if (!response.ok) throw new Error(await response.text());
        output.innerHTML = renderKasaState(await response.json());
        await refreshDeviceLiveState(id);
      } catch (error) {
        output.textContent = String(error);
      } finally {
        kasaStateButton.disabled = false;
        kasaStateButton.textContent = "Read Kasa state";
      }
    });
  }
  const safeControlButton = $("planSafeControlButton");
  if (safeControlButton && safeProfile) {
    safeControlButton.addEventListener("click", async () => {
      const output = $("safeControlOutput");
      safeControlButton.disabled = true;
      safeControlButton.textContent = "Planning...";
      try {
        const response = await fetch(`/control-session-profiles/${encodeURIComponent(safeProfile.profile_id)}/plan`, {method: "POST"});
        if (!response.ok) throw new Error(await response.text());
        const payload = await response.json();
        state.safeControlPlan = payload;
        let operatorReadiness;
        try {
          operatorReadiness = await loadOperatorControlReadiness(safeProfile.profile_id);
        } catch (error) {
          operatorReadiness = {payload: null, operatorStatus: currentOperatorStatus(), message: String(error?.message || error)};
        }
        state.operatorControlReadiness = operatorReadiness.payload;
        output.innerHTML = renderSafeControlPlan(payload) + renderOperatorControlReadiness(
          operatorReadiness.payload, operatorReadiness.operatorStatus, payload, operatorReadiness.message
        );
        updateSafeControlActionState();
      } catch (error) {
        output.textContent = String(error);
      } finally {
        safeControlButton.disabled = false;
        safeControlButton.textContent = "Plan safe-control session";
        updateSafeControlActionState();
      }
    });
  }
  updateSafeControlActionState();
  const operatorExecuteButton = $("executeSafeControlButton");
  if (operatorExecuteButton && safeProfile) {
    operatorExecuteButton.addEventListener("click", async () => {
      const output = $("safeControlOutput");
      const hint = $("safeControlOperatorHint");
      operatorExecuteButton.disabled = true;
      operatorExecuteButton.textContent = "Preparing...";
      try {
        const operator = window.iotOperator;
        if (!operator?.prepareSafeControl || !operator?.executeSafeControl) {
          throw new Error("Operator control module is not available.");
        }
        await operator.refreshStatus();
        const planResponse = await fetch(`/control-session-profiles/${encodeURIComponent(safeProfile.profile_id)}/plan`, {method: "POST"});
        if (!planResponse.ok) throw new Error(await planResponse.text());
        const freshPlan = await planResponse.json();
        state.safeControlPlan = freshPlan;
        const operatorReadiness = await loadOperatorControlReadiness(safeProfile.profile_id);
        state.operatorControlReadiness = operatorReadiness.payload;
        output.innerHTML = renderSafeControlPlan(freshPlan) + renderOperatorControlReadiness(
          operatorReadiness.payload, operatorReadiness.operatorStatus, freshPlan, operatorReadiness.message
        );
        updateSafeControlActionState();
        if (operatorReadiness.payload?.policy_ready !== true) {
          throw new Error("Operator-control prerequisites are no longer ready.");
        }
        if (freshPlan.session_plannable !== true || freshPlan.readiness?.activation_ready !== true) {
          throw new Error("The reviewed profile is no longer activation-ready.");
        }
        const prepared = await operator.prepareSafeControl(safeProfile.profile_id);
        const session = freshPlan.session || {};
        if (prepared.profile_id !== safeProfile.profile_id
            || prepared.state_key !== session.state_key
            || prepared.baseline_value !== session.baseline_value
            || prepared.target_value !== session.target_value) {
          throw new Error("Prepared action changed after planning; plan again.");
        }
        const approved = window.confirm(operatorConfirmationMessage(prepared));
        if (!approved) {
          if (hint) hint.textContent = "Execution cancelled. The unused server confirmation will expire automatically.";
          return;
        }
        operatorExecuteButton.textContent = "Executing...";
        const result = await operator.executeSafeControl(safeProfile.profile_id, prepared.confirmation);
        await refreshDeviceLiveState(id);
        const postResponse = await fetch(`/control-session-profiles/${encodeURIComponent(safeProfile.profile_id)}/plan`, {method: "POST"});
        const postPlan = postResponse.ok ? await postResponse.json() : null;
        if (postPlan) state.safeControlPlan = postPlan;
        let postReadiness = {payload: null, operatorStatus: currentOperatorStatus(), message: ""};
        try {
          postReadiness = await loadOperatorControlReadiness(safeProfile.profile_id);
        } catch (error) {
          postReadiness.message = String(error?.message || error);
        }
        state.operatorControlReadiness = postReadiness.payload;
        output.innerHTML = `<div class="operator-control-result"><strong>Physical target verified</strong><span>${escapeHtml(liveStateLabel(result.state_key))}: ${escapeHtml(liveStateValue(result.state_key, result.value))}</span></div>${postPlan ? renderSafeControlPlan(postPlan) : ""}${renderOperatorControlReadiness(postReadiness.payload, postReadiness.operatorStatus, postPlan, postReadiness.message)}`;
        if (hint) hint.textContent = "Execution verified. Successful actions remain at the requested target.";
      } catch (error) {
        output.textContent = String(error?.message || error);
      } finally {
        updateSafeControlActionState();
      }
    });
  }
  const planButton = $("planCommandButton");
  if (planButton && plannerOperations.length) {
    planButton.addEventListener("click", async () => {
      const operation = $("planOperation").value;
      let parameters = {};
      if (operation === "media.set_volume") parameters = {volume: Number($("planLevel").value)};
      if (operation === "power.set") parameters = {on: $("planPower").value === "true"};
      if (operation === "light.set_brightness") parameters = {brightness: Number($("planLevel").value)};
      const output = $("commandPlanOutput");
      planButton.disabled = true;
      planButton.textContent = "Planning...";
      try {
        const response = await fetch(`/devices/${encodeURIComponent(id)}/command-plan`, {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({operation, parameters}),
        });
        if (!response.ok) throw new Error(await response.text());
        output.textContent = JSON.stringify(await response.json(), null, 2);
      } catch (error) {
        output.textContent = String(error);
      } finally {
        planButton.disabled = false;
        planButton.textContent = "Plan command";
      }
    });
  }
  els.dialog.showModal();
}

$("searchInput").addEventListener("input", (event) => {
  state.search = event.target.value.trim().toLowerCase();
  renderDevices();
});

document.querySelectorAll(".filter").forEach((button) => {
  button.addEventListener("click", () => {
    document.querySelectorAll(".filter").forEach((item) => item.classList.remove("active"));
    button.classList.add("active");
    state.filter = button.dataset.filter;
    syncFilterButtons();
    renderControlCenter();
    renderAreas();
    renderDevices();
  });
});

document.querySelectorAll(".sort-button").forEach((button) => {
  button.addEventListener("click", () => {
    const key = button.dataset.sort;
    state.sort = state.sort.key === key ? {key, dir: -state.sort.dir} : {key, dir: key === "seen" || key === "confidence" ? -1 : 1};
    renderDevices();
  });
});

document.addEventListener("keydown", (event) => {
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName || "");
  if (event.key === "/" && !typing && !event.metaKey && !event.ctrlKey) {
    event.preventDefault();
    $("searchInput").focus();
  } else if (event.key === "Escape" && document.activeElement === $("searchInput")) {
    $("searchInput").value = "";
    state.search = "";
    $("searchInput").blur();
    renderDevices();
  }
});

els.scan.addEventListener("click", manualScan);
$("closeDialog").addEventListener("click", () => els.dialog.close());
$("copyJson").addEventListener("click", async () => {
  if (!state.selected) return;
  await navigator.clipboard.writeText(JSON.stringify(state.selected, null, 2));
  $("copyJson").textContent = "Copied";
  setTimeout(() => $("copyJson").textContent = "Copy JSON", 1200);
});

(async function init() {
  els.rows.innerHTML = Array.from({length: 5}, () => `<tr class="skeleton-row">${"<td><span></span></td>".repeat(6)}</tr>`).join("");
  try {
    await refresh();
    const response = await fetch("/events?limit=15");
    if (response.ok) (await response.json()).forEach((event) => addActivity(event, false));
  } catch (error) {
    addActivity({type: "scan.loop_error", payload: {error: String(error)}, timestamp: new Date().toISOString()});
  }
  connectEvents();
  loadHomeHero();
  renderActivityFilters();
  setInterval(renderShell, 60000);
})();
