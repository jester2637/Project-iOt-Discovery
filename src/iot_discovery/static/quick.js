// Mobile-first quick controls: lights, dimmers and TVs.
// All authority stays server-side; this file only calls window.iotOperator.
(() => {
  const STATE_KEY = {
    "power.set": "power.on",
    "light.set_brightness": "light.brightness",
    "media.set_volume": "media.volume",
  };
  const view = {inventory: null, error: "", busy: new Set(), timer: null, structure: "", refreshSequence: 0, failed: null};
  const $q = (id) => document.getElementById(id);
  const esc = (value) => (typeof escapeHtml === "function" ? escapeHtml(value) : String(value));

  function operator() { return window.iotOperator; }
  function paired() { return operator()?.getStatus?.().session?.authenticated === true; }

  // ---- view switching (owned by shell.js) -----------------------------
  // Controls and the Home quick-row both need the inventory; poll while either shows.
  function onView(name) {
    const wanted = name === "controls" || name === "home";
    if (wanted) refreshInventory();
    schedulePolling(wanted);
  }

  function visibleView() {
    return typeof window.iotCurrentView === "function" ? window.iotCurrentView() : "";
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
    renderHomeRow();
    renderNavStatus();
    renderPanel();
  }

  function renderPanel() {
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

  // ---- Home quick-row: big round tiles under the hero --------------------
  const ICON = (name) => `<svg class="tile-icon" aria-hidden="true"><use href="#i-${name}"/></svg>`;

  function homeTile({label, sub = "", icon, attrs = "", on = false}) {
    return `<button type="button" class="quick-tile${on ? " is-on" : ""}" ${attrs}>
      <span class="tile-disc">${ICON(icon)}</span><span class="tile-label">${esc(label)}</span>${sub ? `<small class="tile-sub">${esc(sub)}</small>` : ""}
    </button>`;
  }

  function renderHomeRow() {
    const row = $q("homeQuickRow");
    if (!row) return;
    const op = operator();
    const status = op?.getStatus?.();
    const inventory = view.inventory;
    const tiles = [];
    if (!op || !status?.supported || status.policy?.operator_sessions_enabled !== true) {
      tiles.push(homeTile({label: "Controls off", sub: "Operator sessions disabled", icon: "lock", attrs: 'data-home-view="controls"'}));
    } else if (!paired()) {
      tiles.push(homeTile({label: "Pair", sub: "to control", icon: "lock", attrs: "data-home-pair"}));
    } else if (inventory?.enabled && inventory.devices.length) {
      for (const device of inventory.devices.filter((d) => hasOp(d, "power.set")).slice(0, 5)) {
        const on = device.state?.["power.on"] === true;
        const busy = view.busy.has(device.device_id);
        tiles.push(homeTile({
          label: device.name,
          sub: busy ? "Sending…" : view.failed === device.device_id ? "Didn't respond" : on ? "On" : device.state?.["power.on"] === false ? "Off" : "Unknown",
          icon: device.kind === "tv" ? "tv" : "bulb",
          on,
          attrs: `data-home-power="${esc(device.device_id)}" role="switch" aria-checked="${on}" aria-label="${esc(device.name)} power"`,
        }));
      }
    }
    const lit = (inventory?.devices || []).filter((d) => d.state?.["power.on"] === true).length;
    tiles.push(homeTile({label: lit ? `${lit} on` : "Lights & TVs", sub: "All controls", icon: "grid", on: lit > 0, attrs: 'data-home-view="controls"'}));
    tiles.push(homeTile({label: "Devices", sub: "Registry", icon: "devices", attrs: 'data-home-view="devices"'}));
    const html = tiles.join("");
    if (row.innerHTML !== html) row.innerHTML = html;
  }

  function renderNavStatus() {
    const node = $q("navControlsStatus");
    if (!node) return;
    const status = operator()?.getStatus?.();
    const inventory = view.inventory;
    if (!status?.supported || status.policy?.operator_sessions_enabled !== true) node.textContent = "Unavailable";
    else if (!paired()) node.textContent = "Pair to control";
    else if (!inventory) node.textContent = view.error ? "Couldn't load" : "Loading…";
    else if (!inventory.enabled) node.textContent = "Turned off on the appliance";
    else {
      const lit = inventory.devices.filter((d) => d.state?.["power.on"] === true).length;
      node.textContent = `${lit} on · ${inventory.devices.length} controls`;
    }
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
    if (!entry || view.busy.has(deviceId) || !paired()) return;
    view.busy.add(deviceId);
    ++view.refreshSequence; // Invalidate any inventory read started before this command.
    syncCard(entry);
    renderHomeRow();
    say(card, "Sending…");
    try {
      const result = await operator().quickControl(deviceId, op, parametersFor(op, value));
      if (result?.executed !== true || result?.verified === false) {
        throw new Error("Command execution was not confirmed.");
      }
      say(card, "Command sent");
    } catch (error) {
      say(card, `${String(error?.message || error)} State uncertain; refreshing.`, true);
      view.failed = deviceId;
      setTimeout(() => { if (view.failed === deviceId) { view.failed = null; renderHomeRow(); } }, 4000);
    } finally {
      try {
        await refreshInventory(true);
      } finally {
        view.busy.delete(deviceId);
        syncCard(deviceEntry(deviceId) || entry);
        renderHomeRow();
        renderNavStatus();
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

  $q("homeQuickRow")?.addEventListener("click", (event) => {
    const tile = event.target.closest(".quick-tile");
    if (!tile) return;
    if (tile.hasAttribute("data-home-pair")) return $q("operatorButton")?.click();
    if (tile.dataset.homeView) return window.iotShowView?.(tile.dataset.homeView);
    if (tile.dataset.homePower) {
      const entry = deviceEntry(tile.dataset.homePower);
      if (entry) send(entry.device_id, "power.set", entry.state?.["power.on"] !== true);
    }
  });

  window.addEventListener("iot-view-change", (event) => onView(event.detail?.view));
  window.addEventListener("iot-operator-status", () => {
    const current = visibleView();
    if (current === "controls" || current === "home") refreshInventory();
    else render();
  });
})();
