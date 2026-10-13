// Mobile-first quick controls: lights, dimmers and TVs.
// All authority stays server-side; this file only calls window.iotOperator.
(() => {
  const STATE_KEY = {
    "power.set": "power.on",
    "light.set_brightness": "light.brightness",
    "media.set_volume": "media.volume",
  };
  const view = {inventory: null, error: "", busy: new Set(), timer: null, structure: "", refreshSequence: 0};
  const $q = (id) => document.getElementById(id);
  const esc = (value) => (typeof escapeHtml === "function" ? escapeHtml(value) : String(value));

  function operator() { return window.iotOperator; }
  function paired() { return operator()?.getStatus?.().session?.authenticated === true; }

  // ---- view switching -------------------------------------------------
  function remember(name) {
    try { localStorage.setItem("iot_dashboard_view", name); } catch (_) { /* optional */ }
  }
  function remembered() {
    try { return localStorage.getItem("iot_dashboard_view"); } catch (_) { return null; }
  }

  function showView(name, persist = true) {
    const controls = name === "controls";
    $q("controlsView").classList.toggle("hidden", !controls);
    $q("devicesView").classList.toggle("hidden", controls);
    for (const [id, active] of [["tabControls", controls], ["tabDevices", !controls]]) {
      $q(id).setAttribute("aria-selected", String(active));
      $q(id).classList.toggle("active", active);
    }
    if (persist) remember(name);
    if (controls) refreshInventory();
    schedulePolling(controls);
  }

  function schedulePolling(on) {
    clearInterval(view.timer);
    view.timer = on ? setInterval(() => {
      if (!document.hidden && view.busy.size === 0 && !document.activeElement?.matches?.(".qc-range")) refreshInventory();
    }, 10000) : null;
  }

  // ---- data -----------------------------------------------------------
  async function refreshInventory(allowBusy = false) {
    const sequence = ++view.refreshSequence;
    if (!paired()) {
      view.inventory = null;
      view.error = "";
      return render();
    }
    try {
      const inventory = await operator().quickControlInventory();
      if (sequence !== view.refreshSequence || (view.busy.size && !allowBusy) || !paired()) return;
      view.inventory = inventory;
      view.error = "";
    } catch (error) {
      if (sequence !== view.refreshSequence || (view.busy.size && !allowBusy)) return;
      view.error = String(error?.message || error);
    }
    render();
  }

  // ---- rendering ------------------------------------------------------
  function emptyMessage(html) {
    $q("quickControls").innerHTML = `<div class="qc-empty">${html}</div>`;
    view.structure = "";
  }

  function render() {
    const root = $q("quickControls");
    if (!operator()) return emptyMessage("Operator support is not loaded.");
    const status = operator().getStatus();
    if (!status.supported || status.policy?.operator_sessions_enabled !== true) {
      return emptyMessage("Operator sessions are disabled on the appliance, so controls are unavailable.");
    }
    if (!status.secure) {
      return emptyMessage("Controls need HTTPS (or localhost). Open the dashboard over HTTPS to continue.");
    }
    if (!paired()) {
      emptyMessage('<p>Pair this phone to control your lights and TVs.</p><button type="button" class="primary qc-pair">Pair this device</button>');
      root.querySelector(".qc-pair")?.addEventListener("click", () => $q("operatorButton")?.click());
      return;
    }
    if (view.error && !view.inventory) return emptyMessage(`${esc(view.error)}<br><button type="button" class="secondary qc-retry">Try again</button>`);
    const inventory = view.inventory;
    if (!inventory) return emptyMessage("Loading controls…");
    if (!inventory.enabled) {
      return emptyMessage(`<p>Quick control is turned off on the appliance.</p><small>${(inventory.reasons || []).map(esc).join("<br>")}</small>`);
    }
    if (!inventory.devices.length) {
      return emptyMessage("No lights or TVs are enabled for control yet. Add them to <code>IOT_DISCOVERY_CONTROL_DEVICES</code>.");
    }

    const structure = JSON.stringify(inventory.devices.map((d) => [d.device_id, d.name, d.area, d.kind, d.controls.map((c) => c.operation)]));
    if (structure !== view.structure) {
      view.structure = structure;
      root.innerHTML = renderGroups(inventory.devices);
    }
    for (const device of inventory.devices) syncCard(device);
    $q("quickControlStatus").textContent = view.error || "";
  }

  function renderGroups(devices) {
    const groups = new Map();
    for (const device of devices) {
      const key = device.area || "Other";
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(device);
    }
    return [...groups.entries()]
      .sort(([a], [b]) => (a === "Other") - (b === "Other") || a.localeCompare(b))
      .map(([area, items]) => `<section class="qc-group" aria-label="${esc(area)}">
        <h3 class="qc-group-title">${esc(area)}</h3>
        <div class="qc-grid">${items.map(renderCard).join("")}</div>
      </section>`).join("");
  }

  const hasOp = (device, op) => device.controls.some((c) => c.operation === op);

  function renderCard(device) {
    const id = esc(device.device_id);
    const name = esc(device.name);
    const parts = [];
    if (hasOp(device, "power.set")) {
      parts.push(`<button type="button" class="qc-toggle" role="switch" aria-checked="false" aria-label="${name} power" data-op="power.set"><span></span></button>`);
    }
    const sliders = [];
    if (hasOp(device, "light.set_brightness")) {
      sliders.push(slider("Brightness", "light.set_brightness", name));
    }
    if (hasOp(device, "media.set_volume")) {
      sliders.push(slider("Volume", "media.set_volume", name));
    }
    const transport = [["media.play", "Play", "▶"], ["media.pause", "Pause", "⏸"], ["media.stop", "Stop", "⏹"]]
      .filter(([op]) => hasOp(device, op))
      .map(([op, label, glyph]) => `<button type="button" class="qc-transport" data-op="${op}" aria-label="${label} ${name}"><span aria-hidden="true">${glyph}</span>${label}</button>`)
      .join("");
    return `<article class="qc-card qc-${esc(device.kind)}" data-device="${id}">
      <header class="qc-head">
        <div class="qc-title"><h4>${name}</h4><small class="qc-sub"></small></div>
        ${parts.join("")}
      </header>
      ${sliders.join("")}
      ${transport ? `<div class="qc-transports">${transport}</div>` : ""}
      <p class="qc-msg" role="status" aria-live="polite"></p>
    </article>`;
  }

  function slider(label, op, name) {
    return `<label class="qc-slider"><span class="qc-slider-top"><span>${label}</span><output>–</output></span>
      <input type="range" class="qc-range" min="0" max="100" step="1" value="0" data-op="${op}" aria-label="${name} ${label.toLowerCase()}"></label>`;
  }

  function cardFor(deviceId) {
    return [...document.querySelectorAll(".qc-card")].find((el) => el.dataset.device === deviceId);
  }

  function syncCard(device) {
    const card = cardFor(device.device_id);
    if (!card) return;
    const state = device.state || {};
    const toggle = card.querySelector(".qc-toggle");
    if (toggle) {
      const on = state["power.on"] === true;
      toggle.setAttribute("aria-checked", String(on));
      card.classList.toggle("is-on", on);
    }
    card.querySelectorAll(".qc-range").forEach((range) => {
      if (document.activeElement === range) return;
      const value = state[STATE_KEY[range.dataset.op]];
      if (typeof value === "number") range.value = String(value);
      range.closest(".qc-slider").querySelector("output").textContent = typeof value === "number" ? `${value}%` : "–";
    });
    const sub = card.querySelector(".qc-sub");
    const transport = state["media.transport_state"];
    const bits = [];
    if (toggle) {
      const stale = device.state_fields?.["power.on"]?.fresh !== true;
      const label = state["power.on"] === true ? "On" : state["power.on"] === false ? "Off" : "State unknown";
      bits.push(stale ? `${label} (stale)` : label);
    }
    if (transport) bits.push(String(transport).replace(/_/g, " ").toLowerCase());
    sub.textContent = bits.join(" · ");
    const busy = view.busy.has(device.device_id);
    card.classList.toggle("is-busy", busy);
    card.querySelectorAll("button, input").forEach((control) => { control.disabled = busy; });
  }

  // ---- actions --------------------------------------------------------
  function deviceEntry(deviceId) {
    return view.inventory?.devices.find((d) => d.device_id === deviceId);
  }

  function say(card, text, bad = false) {
    const msg = card?.querySelector(".qc-msg");
    if (!msg) return;
    msg.textContent = text;
    msg.classList.toggle("bad", bad);
    clearTimeout(msg._t);
    if (text && !bad) msg._t = setTimeout(() => { msg.textContent = ""; }, 2500);
  }

  function parametersFor(op, value) {
    if (op === "power.set") return {on: value};
    if (op === "light.set_brightness") return {brightness: value};
    if (op === "media.set_volume") return {volume: value};
    return {};
  }

  async function send(deviceId, op, value) {
    const entry = deviceEntry(deviceId);
    const card = cardFor(deviceId);
    if (!entry || !card || view.busy.has(deviceId)) return;
    view.busy.add(deviceId);
    ++view.refreshSequence; // Invalidate any inventory read started before this command.
    syncCard(entry);
    say(card, "Sending…");
    try {
      const result = await operator().quickControl(deviceId, op, parametersFor(op, value));
      if (result?.executed !== true || result?.verified === false) {
        throw new Error("Command execution was not confirmed.");
      }
      say(card, "Command sent");
    } catch (error) {
      say(card, `${String(error?.message || error)} State uncertain; refreshing.`, true);
    } finally {
      try {
        await refreshInventory(true);
      } finally {
        view.busy.delete(deviceId);
        syncCard(deviceEntry(deviceId) || entry);
      }
      if (navigator.vibrate) { try { navigator.vibrate(10); } catch (_) { /* optional */ } }
    }
  }

  const root = $q("quickControls");
  root.addEventListener("click", (event) => {
    if (event.target.closest(".qc-retry")) return refreshInventory();
    const control = event.target.closest(".qc-toggle, .qc-transport");
    if (!control || control.disabled) return;
    const card = control.closest(".qc-card");
    if (control.classList.contains("qc-toggle")) {
      send(card.dataset.device, "power.set", control.getAttribute("aria-checked") !== "true");
    } else {
      send(card.dataset.device, control.dataset.op, null);
    }
  });
  root.addEventListener("input", (event) => {
    const range = event.target.closest(".qc-range");
    if (range) range.closest(".qc-slider").querySelector("output").textContent = `${range.value}%`;
  });
  // `change` fires once when the finger lifts, so dragging never floods the device.
  root.addEventListener("change", (event) => {
    const range = event.target.closest(".qc-range");
    if (range) send(range.closest(".qc-card").dataset.device, range.dataset.op, Number(range.value));
  });

  $q("tabControls").addEventListener("click", () => showView("controls"));
  $q("tabDevices").addEventListener("click", () => showView("devices"));
  window.addEventListener("iot-operator-status", () => {
    if (!$q("controlsView").classList.contains("hidden")) refreshInventory();
  });

  const phone = window.matchMedia("(max-width: 640px)").matches;
  showView(remembered() || (phone ? "controls" : "devices"), false);
})();
