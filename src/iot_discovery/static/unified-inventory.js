/* Operator-only, read-only local inventory view.
 * Intentionally no device action endpoints, HTML injection, credentials or
 * storage of HA identifiers. Never use innerHTML for registry display text.
 */
"use strict";
const $ = (id) => document.getElementById(id);
let rows = [];
const label = (value) => String(value ?? "");

function putText(id, value) {
  $(id).textContent = label(value);
}
function cell(tr, primary, secondary, className) {
  const td = document.createElement("td");
  const head = document.createElement("div");
  head.textContent = label(primary);
  if (className) head.className = className;
  td.appendChild(head);
  if (secondary) {
    const sub = document.createElement("div");
    sub.className = "secondary";
    sub.textContent = label(secondary);
    td.appendChild(sub);
  }
  tr.appendChild(td);
  return td;
}
function platformOptions() {
  const choices = [...new Set(rows.flatMap((r) => r.platforms || []))].sort();
  const sel = $("platform");
  const selected = sel.value;
  sel.replaceChildren();
  for (const [key, value] of [["all", "All"], ...choices.map((x) => [x, x])]) {
    const option = document.createElement("option");
    option.value = key;
    option.textContent = value;
    sel.appendChild(option);
  }
  sel.value = choices.includes(selected) ? selected : "all";
}
function render() {
  const tbody = $("rows");
  const needle = $("search").value.trim().toLowerCase();
  const platform = $("platform").value;
  const filtered = rows.filter((r) => {
    if (platform !== "all" && !(r.platforms || []).includes(platform)) return false;
    return [r.name, r.area, r.home_assistant_name, r.model, ...(r.platforms || [])]
      .some((s) => label(s).toLowerCase().includes(needle));
  });
  const fragment = document.createDocumentFragment();
  for (const r of filtered) {
    const tr = document.createElement("tr");
    cell(tr, r.name, r.home_assistant_name !== r.name ? r.home_assistant_name : "", "name");
    cell(tr, r.area || "Unassigned", "");
    const platforms = document.createElement("td");
    if (!(r.platforms || []).length) {
      platforms.textContent = "No enabled entities";
    } else {
      for (const p of r.platforms) {
        const tag = document.createElement("span");
        tag.className = "chip";
        tag.textContent = label(p);
        platforms.appendChild(tag);
      }
    }
    tr.appendChild(platforms);
    cell(tr, r.enabled_entity_count, "");
    cell(tr, "Exact MAC match", "Registration only", "verified");
    fragment.appendChild(tr);
  }
  if (!filtered.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 5;
    td.className = "empty";
    td.textContent = "No confirmed devices match this filter.";
    tr.appendChild(td);
    fragment.appendChild(tr);
  }
  tbody.replaceChildren(fragment);
  putText("visibleCount", `${filtered.length} of ${rows.length} confirmed relationships · read-only`);
}

async function refresh() {
  $("refresh").disabled = true;
  $("connectionState").className = "status-pill";
  putText("connectionState", "Checking");
  $("error").hidden = true;
  try {
    const response = await fetch("/operator/unified-inventory", {
      method: "GET", credentials: "same-origin", cache: "no-store",
      headers: {Accept: "application/json"},
    });
    if (!response.ok) {
      throw new Error(response.status === 403
        ? "Operator session expired. Sign in again through the Project IoT dashboard."
        : "Unified inventory is unavailable. Confirm it is enabled and the Home Assistant registry is readable.");
    }
    const result = await response.json();
    if (!result.read_only || !Array.isArray(result.devices) ||
        result.matching_policy !== "exact_unique_unicast_mac_both_registries") {
      throw new Error("The unified inventory response failed validation.");
    }
    rows = result.devices;
    putText("countConfirmed", result.counts.confirmed);
    putText("countWithEntities", result.counts.confirmed_with_enabled_entities);
    putText("countUnmatched", (result.counts.ha_mac_unmatched || 0) +
      (result.counts.ha_without_mac || 0));
    putText("countAmbiguous", result.counts.ambiguous);
    putText("generated", "Generated " + new Date(result.generated_at_utc).toLocaleString() +
      " · HA registration, not live device status");
    platformOptions();
    render();
    $("connectionState").className = "status-pill ready";
    putText("connectionState", "Read-only · verified");
  } catch (err) {
    $("connectionState").className = "status-pill failed";
    putText("connectionState", "Unavailable");
    $("error").hidden = false;
    $("error").textContent = err.message || "Could not read inventory.";
    rows = [];
    render();
  } finally {
    $("refresh").disabled = false;
  }
}
$("refresh").addEventListener("click", refresh);
$("search").addEventListener("input", render);
$("platform").addEventListener("change", render);
refresh();
