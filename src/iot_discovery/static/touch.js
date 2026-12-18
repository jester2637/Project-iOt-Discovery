(() => {
  const $ = (id) => document.getElementById(id);
  const state = {
    view: "home",
    health: null,
    stats: null,
    inventory: null,
    live: [],
    liveMap: new Map(),
    domain: "all",
    quick: null,
    quickBusy: new Set(),
    quickRefreshSequence: 0,
    toastTimer: null,
    refreshing: false,
  };

  const esc = (value) => String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");

  function toast(message, bad = false) {
    const el = $("touchToast");
    if (!el) return;
    el.textContent = message;
    el.classList.toggle("error", bad);
    el.classList.add("show");
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => el.classList.remove("show"), 2600);
  }

  async function getJson(url, options = {}) {
    const response = await fetch(url, {cache: "no-store", ...options});
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = typeof payload.detail === "string" ? payload.detail : `${response.status} ${response.statusText}`;
      throw new Error(detail);
    }
    return payload;
  }

  function showView(name) {
    state.view = name;
    document.querySelectorAll(".touch-view").forEach((el) => {
      el.classList.toggle("active", el.dataset.view === name);
    });
    document.querySelectorAll(".nav-button").forEach((el) => {
      el.classList.toggle("active", el.dataset.viewTarget === name);
    });
    if (name === "controls") refreshControls();
    if (name === "devices") renderDevices();
    if (name === "system") renderSystem();
    window.dispatchEvent(new CustomEvent("iot-view-change", {detail: {view: name}}));
  }

  function updateClock() {
    const now = new Date();
    $("homeClock").textContent = new Intl.DateTimeFormat(undefined, {
      weekday: "short",
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    }).format(now);
  }

  function setHealthPill(ok, label) {
    const pill = $("healthPill");
    pill.classList.remove("online", "error", "pending");
    pill.classList.add(ok ? "online" : "error");
    pill.querySelector("span").textContent = label;
  }

  function renderHome() {
    const h = state.health;
    const inventory = state.inventory;
    if (!h) return;

    $("homeControlCount").textContent = inventory?.devices_with_logical_controls ?? "—";
    $("homeLiveCount").textContent = h.live_state?.devices ?? "—";
    $("homeFreshness").textContent = h.live_state
      ? `${h.live_state.fresh_fields ?? 0} fresh · ${h.live_state.stale_fields ?? 0} stale`
      : "state snapshots";
    $("homeSourceCount").textContent = h.discovery_sources?.length ?? "—";
    $("homeScanMode").textContent = h.auto_discovery
      ? `auto · ${Math.round(h.scan_interval_seconds || 0)}s`
      : "manual";
    $("homeSystemState").textContent = h.status === "ok" ? "OK" : "Check";
    $("homeSystemNote").textContent = `v${h.version || "?"} · ${h.persistence || "unknown"}`;

    const hailo = $("hailoBadge");
    hailo.classList.remove("online", "offline", "pending");
    hailo.classList.add(h.hailo_device_present ? "online" : "offline");
    hailo.querySelector("small").textContent = h.hailo_device_present ? "Ready" : "Not detected";

    const online = navigator.onLine !== false;
    $("networkDot").classList.remove("online", "offline", "pending");
    $("networkDot").classList.add(online ? "online" : "offline");
    $("networkLabel").textContent = online ? "Local network" : "Network offline";
    $("networkHost").textContent = location.host || "local appliance";

    setHealthPill(h.status === "ok", h.status === "ok" ? "Healthy" : "Check");
  }

  function stateSummary(deviceId) {
    const snapshot = state.liveMap.get(deviceId);
    if (!snapshot) return {label: "No live state", mode: ""};
    const fields = snapshot.fields || {};
    const bits = [];
    if (fields["power.on"]) bits.push(fields["power.on"].value === true ? "On" : "Off");
    if (fields["light.brightness"] && typeof fields["light.brightness"].value === "number") {
      bits.push(`${fields["light.brightness"].value}%`);
    }
    if (fields["media.volume"] && typeof fields["media.volume"].value === "number") {
      bits.push(`Vol ${fields["media.volume"].value}`);
    }
    if (fields["media.transport_state"]?.value) {
      bits.push(String(fields["media.transport_state"].value).replaceAll("_", " ").toLowerCase());
    }
    const mode = snapshot.fresh_fields > 0 ? "fresh" : snapshot.stale_fields > 0 ? "stale" : "";
    return {label: bits.join(" · ") || (snapshot.available ? "Available" : "Unavailable"), mode};
  }

  function renderDevices() {
    const root = $("touchDevices");
    const devices = state.inventory?.devices || [];
    const filtered = state.domain === "all"
      ? devices
      : devices.filter((device) => (device.domains || []).includes(state.domain));

    $("deviceListCount").textContent = filtered.length;
    if (!filtered.length) {
      root.innerHTML = '<div class="empty-card">No devices in this domain.</div>';
      return;
    }

    root.innerHTML = filtered
      .slice()
      .sort((a, b) => String(a.device_name || "").localeCompare(String(b.device_name || "")))
      .map((device) => {
        const live = stateSummary(device.device_id);
        const domains = (device.domains || []).map((domain) => `<span class="domain-chip">${esc(domain)}</span>`).join("");
        return `<article class="device-card">
          <strong>${esc(device.device_name || device.device_id)}</strong>
          <span class="device-state ${live.mode}"><i></i>${esc(live.label)}</span>
          <small>${(device.operations || []).length} logical operation${(device.operations || []).length === 1 ? "" : "s"}</small>
          <div class="device-domains">${domains}</div>
        </article>`;
      }).join("");
  }

  function renderSystem() {
    const h = state.health;
    if (!h) return;
    $("systemService").textContent = h.status === "ok" ? "Healthy" : "Check";
    $("systemVersion").textContent = `Project iOt ${h.version || "?"}`;
    $("systemHailo").textContent = h.hailo_device_present ? "Ready" : "Missing";
    $("systemLive").textContent = h.live_state?.devices ?? "—";
    $("systemLiveDetail").textContent = h.live_state
      ? `${h.live_state.fresh_fields ?? 0} fresh · ${h.live_state.stale_fields ?? 0} stale`
      : "live snapshots";
    $("systemPersistence").textContent = String(h.persistence || "—").toUpperCase();
    $("systemSources").innerHTML = (h.discovery_sources || [])
      .map((source) => `<span class="source-chip">${esc(source)}</span>`).join("");
    $("systemScanInterval").textContent = h.auto_discovery
      ? `Every ${Math.round(h.scan_interval_seconds || 0)} sec`
      : "Manual";
    $("systemControlBoundary").textContent = h.control_enabled
      ? "Core control enabled"
      : "Guarded / quick-control only";
  }

  async function refreshCore({quiet = false} = {}) {
    if (state.refreshing) return;
    state.refreshing = true;
    try {
      const [health, stats, inventory, live] = await Promise.all([
        getJson("/health"),
        getJson("/stats"),
        getJson("/control-inventory"),
        getJson("/live-state"),
      ]);
      state.health = health;
      state.stats = stats;
      state.inventory = inventory;
      state.live = Array.isArray(live) ? live : [];
      state.liveMap = new Map(state.live.map((item) => [item.device_id, item]));
      renderHome();
      renderDevices();
      renderSystem();
      if (!quiet) toast("Dashboard refreshed");
    } catch (error) {
      setHealthPill(false, "Offline");
      if (!quiet) toast(String(error?.message || error), true);
    } finally {
      state.refreshing = false;
    }
  }

  async function runScan() {
    const buttons = [$("homeScanButton"), $("systemScanButton")].filter(Boolean);
    buttons.forEach((button) => { button.disabled = true; button.textContent = "Scanning…"; });
    toast("Discovery scan started");
    try {
      await getJson("/discover", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: "{}",
      });
      await refreshCore({quiet: true});
      toast("Discovery scan complete");
    } catch (error) {
      toast(String(error?.message || error), true);
    } finally {
      buttons.forEach((button) => {
        button.disabled = false;
        button.textContent = button.id === "homeScanButton" ? "Scan now" : "Run discovery scan";
      });
    }
  }

  const STATE_KEY = {
    "power.set": "power.on",
    "light.set_brightness": "light.brightness",
    "media.set_volume": "media.volume",
  };

  function hasOp(device, operation) {
    return (device.controls || []).some((control) => control.operation === operation);
  }

  function quickStateText(device) {
    const s = device.state || {};
    const bits = [];
    if (hasOp(device, "power.set")) {
      const label = s["power.on"] === true ? "On" : s["power.on"] === false ? "Off" : "State unknown";
      bits.push(device.state_fields?.["power.on"]?.fresh === false ? "Last known: " + label + " (stale)" : label);
    }
    if (s["media.transport_state"]) {
      bits.push(String(s["media.transport_state"]).replaceAll("_", " ").toLowerCase());
    }
    return bits.join(" · ");
  }

  function renderQuickCard(device) {
    const s = device.state || {};
    const power = hasOp(device, "power.set")
      ? `<button type="button" class="power-toggle" role="switch" aria-checked="${s["power.on"] === true}" data-op="power.set" aria-label="${esc(device.name)} power"><span></span></button>`
      : "";

    const sliders = [];
    if (hasOp(device, "light.set_brightness")) {
      const value = typeof s["light.brightness"] === "number" ? s["light.brightness"] : 0;
      sliders.push(`<label class="control-slider"><span><span>Brightness</span><output>${value}%</output></span><input type="range" min="0" max="100" step="1" value="${value}" data-op="light.set_brightness"></label>`);
    }
    if (hasOp(device, "media.set_volume")) {
      const value = typeof s["media.volume"] === "number" ? s["media.volume"] : 0;
      sliders.push(`<label class="control-slider"><span><span>Volume</span><output>${value}</output></span><input type="range" min="0" max="100" step="1" value="${value}" data-op="media.set_volume"></label>`);
    }

    const transports = ["media.play", "media.pause", "media.stop"].filter((op) => hasOp(device, op));
    const transport = transports.length
      ? `<div class="transport-row">${transports.map((op) => {
          const label = op.split(".")[1];
          const glyph = label === "play" ? "▶" : label === "pause" ? "⏸" : "⏹";
          return `<button type="button" data-op="${op}" aria-label="${label} ${esc(device.name)}">${glyph}</button>`;
        }).join("")}</div>`
      : "";

    return `<article class="touch-control-card ${s["power.on"] === true ? "is-on" : ""}" data-device="${esc(device.device_id)}">
      <div class="control-card-head">
        <div class="control-card-title"><strong>${esc(device.name || device.device_id)}</strong><small>${esc(quickStateText(device))}</small></div>
        ${power}
      </div>
      ${sliders.join("")}
      ${transport}
      <p class="control-msg" role="status"></p>
    </article>`;
  }

  function renderControls() {
    if (state.quickBusy.size) return;
    const root = $("touchControls");
    const op = window.iotOperator;
    if (!op) {
      root.innerHTML = '<div class="empty-card">Operator support is not available.</div>';
      return;
    }
    const status = op.getStatus();
    if (!status.supported || status.policy?.operator_sessions_enabled !== true) {
      root.innerHTML = '<div class="empty-card">Operator sessions are disabled on this appliance.</div>';
      return;
    }
    if (!status.secure) {
      root.innerHTML = '<div class="empty-card">Controls require HTTPS or localhost.</div>';
      return;
    }
    if (status.session?.authenticated !== true) {
      root.innerHTML = '<div class="empty-card"><span>Pair this touchscreen to use local controls.</span><button class="touch-button primary pair-touchscreen" type="button">Pair touchscreen</button></div>';
      root.querySelector(".pair-touchscreen")?.addEventListener("click", () => $("operatorButton")?.click());
      return;
    }
    const inventory = state.quick;
    if (!inventory) {
      root.innerHTML = '<div class="empty-card">Loading controls…</div>';
      return;
    }
    if (!inventory.enabled) {
      const reasons = (inventory.reasons || []).map(esc).join("<br>");
      root.innerHTML = `<div class="empty-card"><span>Quick control is currently closed.</span><small>${reasons}</small></div>`;
      return;
    }
    if (!(inventory.devices || []).length) {
      root.innerHTML = '<div class="empty-card">No devices are currently enabled for quick control.</div>';
      return;
    }

    const groups = new Map();
    for (const device of inventory.devices) {
      const area = device.area || "House";
      if (!groups.has(area)) groups.set(area, []);
      groups.get(area).push(device);
    }
    root.innerHTML = [...groups.entries()]
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([area, devices]) => `<div class="control-group-title">${esc(area)}</div>${devices
        .slice()
        .sort((a, b) => String(a.name || "").localeCompare(String(b.name || "")))
        .map(renderQuickCard).join("")}`).join("");
  }

  async function refreshControls() {
    if (state.quickBusy.size) return;
    const sequence = ++state.quickRefreshSequence;
    const op = window.iotOperator;
    if (!op) return renderControls();
    const status = op.getStatus();
    if (status.session?.authenticated !== true) {
      state.quick = null;
      return renderControls();
    }
    try {
      const inventory = await op.quickControlInventory();
      if (sequence !== state.quickRefreshSequence || state.quickBusy.size) return;
      state.quick = inventory;
    } catch (error) {
      if (sequence !== state.quickRefreshSequence || state.quickBusy.size) return;
      state.quick = null;
      $("touchControls").innerHTML = `<div class="empty-card">${esc(error?.message || error)}</div>`;
      return;
    }
    renderControls();
  }

  function quickDevice(deviceId) {
    return state.quick?.devices?.find((device) => device.device_id === deviceId);
  }

  function quickParams(operation, value) {
    if (operation === "power.set") return {on: value};
    if (operation === "light.set_brightness") return {brightness: value};
    if (operation === "media.set_volume") return {volume: value};
    return {};
  }

  async function sendQuick(deviceId, operation, value, card) {
    if (!window.iotOperator || state.quickBusy.has(deviceId)) return;
    const device = quickDevice(deviceId);
    if (!device) return;
    const msg = card?.querySelector(".control-msg");
    state.quickBusy.add(deviceId);
    ++state.quickRefreshSequence;
    const inputs = card ? [...card.querySelectorAll("button, input")] : [];
    inputs.forEach((input) => { input.disabled = true; });
    card?.setAttribute("aria-busy", "true");
    if (msg) { msg.textContent = "Sending…"; msg.classList.remove("error"); }

    try {
      const result = await window.iotOperator.quickControl(deviceId, operation, quickParams(operation, value));
      if (result?.executed === false) throw new Error("Device command was not executed.");
      if (msg) msg.textContent = "Done";
      if (navigator.vibrate) {
        try { navigator.vibrate(10); } catch (_) { /* optional */ }
      }
    } catch (error) {
      toast(String(error?.message || error) + " State may be uncertain; refreshing.", true);
      if (msg) {
        msg.textContent = String(error?.message || error);
        msg.classList.add("error");
      }
    } finally {
      state.quickBusy.delete(deviceId);
      try {
        await refreshControls();
      } finally {
        inputs.forEach((input) => { input.disabled = false; });
        card?.setAttribute("aria-busy", "false");
      }
    }
  }

  $("touchControls").addEventListener("click", (event) => {
    const control = event.target.closest("[data-op]");
    if (!control) return;
    const card = control.closest(".touch-control-card");
    if (!card || control.disabled || state.quickBusy.has(card.dataset.device)) return;
    const operation = control.dataset.op;
    if (operation === "power.set") {
      const next = control.getAttribute("aria-checked") !== "true";
      sendQuick(card.dataset.device, operation, next, card);
    } else if (["media.play", "media.pause", "media.stop"].includes(operation)) {
      sendQuick(card.dataset.device, operation, null, card);
    }
  });

  $("touchControls").addEventListener("input", (event) => {
    const range = event.target.closest('input[type="range"][data-op]');
    if (!range) return;
    const output = range.closest(".control-slider")?.querySelector("output");
    if (output) output.textContent = range.dataset.op === "light.set_brightness" ? `${range.value}%` : range.value;
  });

  $("touchControls").addEventListener("change", (event) => {
    const range = event.target.closest('input[type="range"][data-op]');
    if (!range) return;
    const card = range.closest(".touch-control-card");
    sendQuick(card.dataset.device, range.dataset.op, Number(range.value), card);
  });

  document.querySelectorAll("[data-view-target]").forEach((button) => {
    button.addEventListener("click", () => showView(button.dataset.viewTarget));
  });

  document.querySelectorAll(".domain-tab").forEach((button) => {
    button.addEventListener("click", () => {
      state.domain = button.dataset.domain;
      document.querySelectorAll(".domain-tab").forEach((tab) => tab.classList.toggle("active", tab === button));
      renderDevices();
    });
  });

  $("homeScanButton").addEventListener("click", runScan);
  $("systemScanButton").addEventListener("click", runScan);
  $("systemRefreshButton").addEventListener("click", () => refreshCore());
  $("controlsRefreshButton").addEventListener("click", refreshControls);

  async function keyboardAction(action) {
    try {
      return await getJson(`/touch/keyboard/${action}`, {method: "POST"});
    } catch (error) {
      toast(`Keyboard: ${String(error?.message || error)}`, true);
      return null;
    }
  }

  $("keyboardButton").addEventListener("click", () => keyboardAction("toggle"));

  let keyboardHideTimer = null;
  document.addEventListener("focusin", (event) => {
    const target = event.target;
    if (!(target instanceof HTMLElement)) return;
    if (!target.matches('input:not([type="range"]):not([type="button"]):not([type="submit"]):not([type="checkbox"]):not([type="radio"]), textarea, [contenteditable="true"]')) return;
    clearTimeout(keyboardHideTimer);
    keyboardAction("show");
  });

  document.addEventListener("focusout", (event) => {
    const target = event.target;
    if (!(target instanceof HTMLElement)) return;
    if (!target.matches('input:not([type="range"]):not([type="button"]):not([type="submit"]):not([type="checkbox"]):not([type="radio"]), textarea, [contenteditable="true"]')) return;
    clearTimeout(keyboardHideTimer);
    keyboardHideTimer = setTimeout(() => {
      const active = document.activeElement;
      const stillEditing = active instanceof HTMLElement &&
        active.matches('input:not([type="range"]):not([type="button"]):not([type="submit"]):not([type="checkbox"]):not([type="radio"]), textarea, [contenteditable="true"]');
      if (!stillEditing) keyboardAction("hide");
    }, 180);
  });

  const exitDialog = $("exitDashboardDialog");
  $("exitDashboardButton").addEventListener("click", () => exitDialog.showModal());
  $("closeExitDialog").addEventListener("click", () => exitDialog.close());
  $("cancelExitButton").addEventListener("click", () => exitDialog.close());
  $("confirmExitButton").addEventListener("click", async () => {
    const button = $("confirmExitButton");
    button.disabled = true;
    button.textContent = "Exiting…";
    try {
      await getJson("/touch/exit", {method: "POST"});
      toast("Returning to desktop");
    } catch (error) {
      button.disabled = false;
      button.textContent = "Exit to desktop";
      toast(String(error?.message || error), true);
    }
  });

  window.addEventListener("iot-operator-status", () => {
    if (state.view === "controls") refreshControls();
  });
  window.addEventListener("online", renderHome);
  window.addEventListener("offline", renderHome);

  updateClock();
  setInterval(updateClock, 30000);
  refreshCore({quiet: true});
  setInterval(() => {
    if (!document.hidden) refreshCore({quiet: true});
  }, 30000);
})();