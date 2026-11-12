# Phase 2 — Secure Unified Inventory Interface

**Prepared:** 2026-11-12, America/New_York  
**Branch:** `feature/phase2-ha-identity-crosswalk-20261111`  
**PR:** https://github.com/jester2637/Project-iOt-Discovery/pull/102  
**Status:** Source implemented and regression-tested; live Pi activation remains gated.

## Scope and trust model

The Project IoT web service can display a **read-only** unified inventory of
the current Project IoT discovery registry and Home Assistant's registered
devices. The only confirmed identities are *unique 48-bit unicast MAC
matches in both registries*. A HA device's editable name, matching IP address,
model or SmartThings cloud ID is insufficient to confirm identity.

There is **no control endpoint** in this feature. It does not modify
Project IoT devices, Home Assistant registries, Apple Home/Siri exposure,
network settings, the Pi kiosk or any stored SmartThings links.

The authenticated JSON projection intentionally omits:

- All MAC addresses and all raw HA/Project IoT device IDs.
- SmartThings cloud UUIDs, serial numbers, tokens and API credentials.
- HA `core.config_entries`, HomeKit pairing state, recorder history and
  secret files — they are never read.
- Raw live-state values and any claim that registration means online status.
- The 15 unverified SmartThings alias/model review candidates.

The view shows sanitized display name, area, manufacturer/model,
HA platform names, count of enabled HA entities and a fixed
`confirmed_unique_mac` / `registered_not_live_checked` status.

## Access control

The feature **defaults to disabled**, regardless of any existing dashboard
or operator session.

- `IOT_DISCOVERY_UNIFIED_INVENTORY_ENABLED=1` explicitly enables it.
- `IOT_DISCOVERY_HA_STORAGE_DIR` must name the existing HA `.storage`
  directory; *only* `core.device_registry` and `core.entity_registry`
  are readable source files.
- `GET /operator/unified-inventory` returns the JSON projection.
- `GET /operator/unified-inventory/view` serves the responsive, static
  browser UI from `src/iot_discovery/static/unified-inventory.html`.

**Both GET routes require an authenticated existing Project IoT operator
session cookie.** The existing session verifier binds cookie to client
address, user agent, expiry and HTTPS (except loopback). No new password,
API key, query-string token or permission to execute physical controls
is created. Cross-site credential reads are not enabled; the UI fetches its
JSON from the same origin and renders all device names via `textContent`,
not raw HTML.

API response is `Cache-Control: no-store, private` with `Vary: Cookie`;
HTML also sets a restrictive Content-Security-Policy and forbids framing.
A missing session is 403, a disabled feature or unreadable HA registry is
503, without disclosing filesystem paths or identifiers. Browser controls
are limited to **Refresh, Find device, and Platform filter**.

This feature is **not** Home Assistant single sign-on. A signed-in HA user
does not automatically gain access to the separate Project IoT operator
inventory. Do not weaken the access boundary to make embedding easier.

## Predeployment, no-write acceptance

Source work can run in a detached Phase 2 checkout without touching either
running service. After CP-Server comes back online, run these **as iotuser
without sudo**. These commands read only the SQLite registry and HA's two
nonsecret registry files:

```sh
work=/home/iotuser/project-iot-phase2
core=/home/iotuser/project-iot-discovery
ha=/home/iotuser/project-iot-homekit/deploy/home-assistant/config/.storage

git -C "$work" fetch origin feature/phase2-ha-identity-crosswalk-20261111
git -C "$work" checkout --detach FETCH_HEAD

PYTHONPATH="$work/src" "$core/.venv/bin/python" -m pytest -q \
    "$work/tests/test_unified_inventory_api.py" \
    "$work/tests/test_phase2_unified_preflight.py" \
    "$work/tests/test_phase2_ha_crosswalk.py" \
    "$work/tests/test_phase2_smartthings_review.py"

PYTHONPATH="$work/src" "$core/.venv/bin/python" \
    "$work/scripts/phase2_unified_preflight.py" \
    --project-db "$core/data/iot_discovery.db" \
    --ha-storage "$ha"
```

The preflight compares the independent Phase 2 crosswalk's counts with
the new UI projection's counts for confirmed/ambiguous/unmatched devices
and all registry totals. **Any mismatch is a hard failure**. It emits
only redacted counts and never writes a new report.

Use no-write checks to verify HA registry readability, operator session
policy and service health. Never print HA `core.config_entries`,
private session cookies, pairing PINs, or service environment secrets.
Do not copy HA `.storage` into Git.

## Live Pi preflight — 2026-11-12, 11:37–11:40 ET

CP-Server was reconnected and authorized Pi SSH succeeded. On the Pi,
the detached Phase 2 checkout was updated to `8efd8e0`; **36 targeted
tests passed**. The read-only `phase2_unified_preflight.py` compared the
new UI projection against the independent exact-MAC crosswalk.

**All seven checks passed:** confirmed, ambiguous, unmatched-MAC,
missing-MAC, Project IoT totals, HA device totals and HA entity totals.
The current live source snapshot showed:

| Metric | Live count |
|---|---:|
| Project IoT devices | 112 |
| HA devices | 58 |
| HA entities | 216 |
| Confirmed exact one-to-one matches | **21** |
| Confirmed with at least one enabled HA entity | 20 |
| Ambiguous matches | **0** |
| HA MAC-bearing unmatched | 2 |
| HA with no usable MAC | 35 |

These totals differ from the original Nov 11 inventory (57 HA devices,
181 HA entities); they are **current live registry counts**, not a
regression or claim of additional physical matching.

The running systemd service is `iot-discovery.service` under account
`iotuser`. Both required HA registry files are readable by that account
without sudo, and the HA `config` directory remains private to
`iotuser`. Current Project IoT operator sessions are enabled with a
15-minute expiry and HTTPS transport requirement. Home Assistant HTTP
returned 200; Project IoT `/health` returned OK. Kasa-derived 24/24
state fields were fresh. The Project IoT service still reports
`NRestarts=0` and `ActiveEnterTimestamp=2026-11-11 18:04:09 EST`.

No production branch change, service restart, Home Assistant write,
HomeKit change, device command or registry mutation occurred. The
production service still runs commit `cb72c97`; the secure inventory
API is **not yet activated**.

Latest cloud CI for commit `8efd8e0` passed both the privacy/identity
job and the full Project IoT regression suite (910 tests).

## Production activation: held pending owner authorization

The new API/view is included in the Phase 2 branch, **not** the current
production Project IoT service. Prior to deployment, ensure:

1. Phase 1's 24-hour soak acceptance has finished or the owner approves
   interrupting that validation window. Replacing/restarting Project IoT
   resets service uptime and would invalidate a continuous 24-hour claim.
2. The full CI and live read-only preflight pass.
3. The intended operator session capability is available and working.
4. The owner explicitly authorizes the service/configuration change and
   understands the current HA/Siri controls are independent.
5. A recovery checkpoint and exact production commit are recorded.

Only after those gates, a staged and reviewed privileged deployment can
introduce the two nonsecret environment settings:

```ini
[Service]
Environment=IOT_DISCOVERY_UNIFIED_INVENTORY_ENABLED=1
Environment=IOT_DISCOVERY_HA_STORAGE_DIR=/home/iotuser/project-iot-homekit/deploy/home-assistant/config/.storage
```

These lines go in an approved systemd service override, **not in HA**
and not in an operator browser. A controlled service restart is needed
to load both the new source code and environment. Do not silently
alter the currently running production branch; PR #102 remains draft
until the owner accepts the deployment.

**Rollback:** Disable `IOT_DISCOVERY_UNIFIED_INVENTORY_ENABLED`, remove the
HA directory override if no longer used, restore prior production commit,
reload systemd and restart *only after* the owner-approved maintenance gate.
No database migration, HA pairing change or registry conversion is required.

## User acceptance after approved deployment

On the trusted local network, sign into the existing Project IoT
operator session, then open:

`https://192.168.99.129:8080/operator/unified-inventory/view`

Expect 21 confirmed relationships initially, including all 19 native
TP-Link/Kasa devices, one webOS device and one hub without enabled HA
entities, if the live registry still matches the November 11 snapshot.
Review on the Pi 7-inch touchscreen as a responsive browser page, confirm
no identifiers or control operations appear, and test expired-session
handling.

**Important:** The user-approved Home Assistant kiosk remains the default;
this page is a separate Project IoT operator view, not silently added as a
new HA control panel. A link can be added to HA's System Status view after
visual/privacy acceptance.

## Remaining work

- [x] Exact-MAC-only crosswalk and SmartThings review queue.
- [x] Read-only projected API and operator-protected responsive view in source.
- [x] Browser redaction, duplicate-MAC and authentication regressions.
- [x] Independent crosswalk-to-projection preflight script.
- [ ] Live Pi preflight, with real registry and operator permissions.
- [ ] Approval to deploy new code and enable feature flag after Phase 1 soak.
- [ ] Physical 7-inch view acceptance and operator session behavior review.
- [ ] Resolve SmartThings UUID mappings only with independent user/vendor evidence.
- [ ] Add link from authenticated HA System Status view after acceptance.

**Do not describe Phase 2 as production-deployed until the live gate passes.**
