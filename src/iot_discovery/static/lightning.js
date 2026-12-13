// Lightning page: read-only Ford F-150 Lightning status.
// Reads /api/vehicles/lightning from this appliance only. The appliance talks to
// Ford on its own schedule, so polling this endpoint never adds calls to Ford.
(() => {
  const REFRESH_MS = 60_000;
  const $ = (id) => document.getElementById(id);
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
  const fmt = (value, suffix = "") => (value === null || value === undefined ? "—" : `${value}${suffix}`);

  function ago(iso) {
    if (!iso) return "—";
    const then = Date.parse(iso);
    if (Number.isNaN(then)) return "—";
    const minutes = Math.round((Date.now() - then) / 60000);
    if (minutes < 1) return "Just now";
    if (minutes < 60) return `${minutes} min ago`;
    const hours = Math.round(minutes / 60);
    if (hours < 48) return `${hours} hr ago`;
    return `${Math.round(hours / 24)} days ago`;
  }

  function list(target, rows) {
    target.innerHTML = rows
      .filter(([, value]) => value !== null && value !== undefined && value !== "")
      .map(([label, value, tone]) => `<div><dt>${esc(label)}</dt><dd${tone ? ` class="${tone}"` : ""}>${esc(value)}</dd></div>`)
      .join("") || `<div><dt>Status</dt><dd>Not reported</dd></div>`;
  }

  function chip(id, value, tone) {
    const el = $(id);
    if (!el) return;
    el.classList.remove("accent", "warm", "bad");
    if (tone) el.classList.add(tone);
    el.querySelector("strong").textContent = value;
  }

  const NOTICES = {
    not_configured: {
      title: "Set up your Lightning",
      steps: [
        "Create a free Ford developer app for personal use at developer.ford.com.",
        "On the Pi, run: .venv/bin/python scripts/ford_link.py",
        "Paste the Client ID and Secret, sign in with your Ford account, and approve read access.",
      ],
    },
    not_linked: {
      title: "Link your truck",
      steps: ["On the Pi, run: .venv/bin/python scripts/ford_link.py and follow the sign-in steps."],
    },
    relink_needed: {
      title: "Sign in to Ford again",
      steps: ["Ford's sign-in expired or was revoked. On the Pi, run: .venv/bin/python scripts/ford_link.py"],
    },
  };

  function renderNotice(data) {
    const notice = $("lightningNotice");
    const info = NOTICES[data.state];
    if (!info && !data.message) {
      notice.hidden = true;
      return;
    }
    notice.hidden = false;
    notice.className = `lightning-notice ${data.state === "relink_needed" || data.state === "error" ? "bad" : ""}`;
    notice.innerHTML = info
      ? `<strong>${esc(info.title)}</strong><ol>${info.steps.map((step) => `<li>${esc(step)}</li>`).join("")}</ol>`
      : `<span>${esc(data.message)}</span>`;
  }

  function renderTires(tires) {
    const target = $("lightningTires");
    if (!tires || !tires.psi) {
      target.innerHTML = `<p class="lightning-empty">Not reported by this truck yet.</p>`;
      return;
    }
    const placard = tires.placard_psi;
    const cell = (key, label) => {
      const psi = tires.psi[key];
      const low = placard && psi !== undefined && psi < placard * 0.9;
      return `<div class="tire ${low ? "low" : ""}"><strong>${esc(fmt(psi))}</strong><span>${esc(label)}</span></div>`;
    };
    target.innerHTML = `
      <div class="tire-layout" aria-label="Tire pressures in psi">
        ${cell("front_left", "Front left")}${cell("front_right", "Front right")}
        <svg class="tire-truck" aria-hidden="true"><use href="#i-truck"/></svg>
        ${cell("rear_left", "Rear left")}${cell("rear_right", "Rear right")}
      </div>
      <p class="lightning-empty">psi${placard ? ` · recommended ${esc(placard)}` : ""}</p>`;
  }

  function renderLocation(location) {
    const target = $("lightningLocation");
    if (!location) {
      target.innerHTML = `<p class="lightning-empty">Not reported by this truck yet.</p>`;
      return;
    }
    const lat = Number(location.lat);
    const lon = Number(location.lon);
    const map = `https://www.openstreetmap.org/?mlat=${lat}&mlon=${lon}#map=16/${lat}/${lon}`;
    target.innerHTML = `
      <strong class="lightning-coords">${esc(lat.toFixed(5))}, ${esc(lon.toFixed(5))}</strong>
      <span class="lightning-empty">Updated ${esc(ago(location.updated))}</span>
      <a class="secondary lightning-map" href="${esc(map)}" target="_blank" rel="noreferrer noopener">Open map</a>`;
  }

  function render(data) {
    const nav = $("navLightningStatus");
    if (nav) nav.textContent = data.headline || "Offline";
    const info = data.info || {};
    const name = [info.year, info.model].filter(Boolean).join(" ") || "Lightning";
    $("lightningTitle").textContent = info.name && info.name !== info.model ? info.name : "Lightning";
    $("lightningSubtitle").textContent = data.sample
      ? `${name} · sample data`
      : data.vehicle ? `${name}${info.vin_suffix ? ` · VIN …${info.vin_suffix}` : ""}` : (data.message || "Not connected");
    renderNotice(data.vehicle && data.state === "ok" ? {state: "ok", message: ""} : data);

    const body = $("lightningBody");
    const vehicle = data.vehicle;
    body.hidden = !vehicle;
    if (!vehicle) return;

    const battery = vehicle.battery || {};
    const percent = battery.percent;
    $("lightningPercent").textContent = fmt(percent, "%");
    $("lightningRange").textContent = `${fmt(battery.range_mi)} mi range`;
    const fill = $("lightningBarFill");
    fill.style.width = `${Math.max(0, Math.min(100, Number(percent) || 0))}%`;
    fill.className = percent !== null && percent !== undefined && percent < 20 ? "low" : (vehicle.charging?.active ? "charging" : "");
    const meter = $("lightningMeter");
    if (percent !== null && percent !== undefined) meter.setAttribute("aria-valuenow", String(percent));

    const charging = vehicle.charging || {};
    chip("lightningChargeChip", charging.active ? charging.label : charging.plug_label || "—",
      charging.fault ? "bad" : charging.active ? "accent" : "");
    const locks = vehicle.locks || {};
    const openDoors = vehicle.open_doors || [];
    chip("lightningLockChip", openDoors.length ? `${openDoors.length} open` : locks.label || "—",
      openDoors.length || locks.state === "unlocked" ? "warm" : "");
    chip("lightningUpdatedChip", ago(vehicle.updated || data.fetched_at), data.state === "stale" ? "warm" : "");

    list($("lightningCharge"), [
      ["Status", charging.label, charging.fault ? "bad" : charging.active ? "accent" : ""],
      ["Plug", charging.plug_label],
      ["Rate", charging.power_kw !== null && charging.power_kw !== undefined ? `${charging.power_kw} kW` : null],
      ["Full in", charging.minutes_to_full ? `${Math.floor(charging.minutes_to_full / 60)} hr ${charging.minutes_to_full % 60} min` : null],
      ["Energy added", charging.energy_added_kwh ? `${charging.energy_added_kwh} kWh` : null],
      ["Charger", charging.power_type],
    ]);
    renderLocation(vehicle.location);
    renderTires(vehicle.tires);
    list($("lightningVehicle"), [
      ["Doors", openDoors.length ? `Open: ${openDoors.join(", ")}` : locks.label, openDoors.length || locks.state === "unlocked" ? "warm" : ""],
      ["Odometer", vehicle.odometer_mi !== null && vehicle.odometer_mi !== undefined ? `${Number(vehicle.odometer_mi).toLocaleString()} mi` : null],
      ["Ignition", vehicle.ignition],
      ["Outside", vehicle.outside_temp_f !== null && vehicle.outside_temp_f !== undefined ? `${vehicle.outside_temp_f}°F` : null],
      ["12V battery", vehicle.low_voltage_battery_v ? `${vehicle.low_voltage_battery_v} V` : null],
    ]);
  }

  async function load() {
    try {
      const response = await fetch("/api/vehicles/lightning", {headers: {Accept: "application/json"}});
      if (!response.ok) throw new Error(String(response.status));
      render(await response.json());
    } catch (_) {
      const nav = $("navLightningStatus");
      if (nav) nav.textContent = "Offline";
    }
  }

  load();
  setInterval(load, REFRESH_MS);
  window.addEventListener("iot-view-change", (event) => {
    if (event.detail?.view === "lightning") load();
  });
})();
