# Project iOt Discovery

Project iOt Discovery is a standalone, local-first universal device discovery and control plane. It is AI-agnostic: Jarvis may be one client, but the platform is not coupled to Jarvis or any specific model.

## Current appliance foundation

The Raspberry Pi 5 appliance currently provides:

- active IPv4 neighbor / ARP discovery
- mDNS / DNS-SD / Bonjour discovery
- SSDP / UPnP discovery
- Bluetooth Low Energy advertisement discovery
- TP-Link Kasa local discovery via `python-kasa` (UDP 9999/20002)
- conservative cross-protocol identity resolution
- evidence-backed candidate identity links without automatic merging
- deterministic evidence-backed device categorization
- SQLite-backed device identity and observation history
- local IEEE OUI manufacturer enrichment
- REST API and OpenAPI documentation
- MCP server for AI-agnostic registry access
- WebSocket live event stream
- responsive local dashboard
- automatic background discovery
- Universal Capability Contract and adapter catalog
- read-only adapter verification and live UPnP AV state
- dry-run command planning with mutating control disabled by default
- Hailo-8 hardware/runtime detection

The identity registry intentionally under-merges ambiguous evidence rather than incorrectly combining physical devices.

## BLE privacy behavior

BLE random/private addresses are treated carefully. Anonymous rotating advertisements are counted as live observations but are not promoted into durable device identities. Named random-address devices can receive a deterministic local fingerprint from their advertised name, manufacturer ID, and service UUIDs so address rotation does not create a new device on every scan.

Public BLE addresses remain durable identifiers. This prevents the persistent registry from growing indefinitely because of normal BLE privacy behavior.

## Dashboard

When the service is running, open:

```text
http://<pi-address>:8080/
```

The dashboard shows registry totals, LAN/BLE counts, multi-source correlations, classified-device count, candidate identity matches, observation count, category filtering/search, classification evidence, capability contracts, adapter readiness, read-only adapter probes/state, dry-run command plans, per-device details, and live scan activity.

Interactive API documentation remains available at `/docs`.

### Ford F-150 Lightning page

The **Lightning** page shows the truck's battery, range, charging status and rate, plug state, location, door locks, tire pressures, odometer and more, with a one-line status beside it in the sidebar. It uses Ford's FordConnect Query API and is read-only: the appliance only ever reads from Ford, and the dashboard has no lock, unlock, start or climate controls.

One-time setup:

1. Sign in at [developer.ford.com](https://developer.ford.com) and create an application for personal use. Tick all vehicle types and all available data categories, and register this redirect URL exactly: `http://localhost/fordconnect`. Copy the Client ID and Client Secret it shows.
2. On the Pi, as the service user, run `.venv/bin/python scripts/ford_link.py` from the project folder. Paste the Client ID and Secret, open the sign-in address it prints, sign in with the Ford account the truck is on, and approve access. Your browser then lands on an error page at `http://localhost/fordconnect?code=...`; copy that whole address back into the script within a few minutes.
3. Pair an operator session in the dashboard (HTTPS for non-loopback access). The page fills in on the next successful poll. Nothing needs restarting.

Secrets stay in `<data dir>/ford/` (`credentials.json` and `tokens.json`, owner-read-only and git-ignored). `IOT_DISCOVERY_FORD_CLIENT_ID` / `IOT_DISCOVERY_FORD_CLIENT_SECRET` / `IOT_DISCOVERY_FORD_REDIRECT_URI`, or systemd credentials named `ford_client_id`, `ford_client_secret` and `ford_redirect_uri`, override the file. `scripts/ford_link.py --status` shows what is set without contacting Ford, and `--forget` securely removes the local link, clears cached vehicle data on the next dashboard request, and prevents an in-flight token refresh from restoring the old link. This is local unlinking; withdraw consent in Ford account settings if you also want Ford-side revocation.

The appliance asks Ford for new data every 5 minutes (`IOT_DISCOVERY_FORD_POLL_INTERVAL`, minimum 120 seconds), backs off when Ford is slow or asks it to wait, refreshes the sign-in on its own, and shows the last reading marked as stale when Ford doesn't answer or the source timestamps are missing or older than 15 minutes or twice the configured poll interval, whichever is longer. A successful HTTP response is not proof that the truck has reported fresh telemetry. If Ford revokes the sign-in, the page asks you to run the link script again and the appliance stops calling Ford until you do. Set `IOT_DISCOVERY_FORD_ENABLED=0` to turn the poller off.

Ford's FordConnect Query documentation is only visible to signed-in developers, so the default endpoints come from working open-source clients. If Ford's portal lists different ones, set `IOT_DISCOVERY_FORD_AUTH_URL`, `IOT_DISCOVERY_FORD_TOKEN_URL` or `IOT_DISCOVERY_FORD_API_BASE`. Metrics the truck doesn't report show as "Not reported"; `/api/vehicles/lightning` lists the metric names Ford sent, which helps match any that are named differently. The endpoint requires a paired operator session and HTTPS (or local loopback), with responses marked private and no-store. Only explicit synthetic sample mode is exempt. The ordinary MCP endpoint never exposes vehicle telemetry. For AI clients, enable the dedicated authenticated vehicle MCP service described below. The dashboard requests cached data only; this does not increase the Ford request rate.

### Authenticated vehicle MCP for Jarvis and other clients

The separate **/vehicle-mcp/** Streamable HTTP endpoint is disabled by default, has one read-only tool (get_lightning_energy_status), and verifies a dedicated bearer token on **every** request. It requires HTTPS or a loopback client and does not publish location, lock state, VIN or credentials. The tool reports Ford source times, fetch time and current_energy_data; agents must not treat last-known or synthetic telemetry as current.

Enable it deliberately with the service drop-in at deploy/vehicle-mcp.conf.example. Generate a random URL-safe token of at least 32 characters in a private owner-only file (0600) at the configured path. The systemd credential vehicle_mcp_token takes precedence when present. Deliver the secret to the intended client through a secure local credential store, not source code, browser JavaScript, a public MCP route or chat. Use the header Authorization: Bearer [token] and the certificate-validated HTTPS URL ending in /vehicle-mcp/. Deleting the token or disabling the feature blocks future requests, with no change to the ordinary /mcp/ endpoint.

The dedicated /touch kiosk includes the same Lightning page as the web dashboard, and retains its existing local exit and keyboard controls. Existing Home Assistant kiosk selection remains unchanged. The authenticated unified inventory is linked from the dashboard when enabled and paired.

## API and events

Key endpoints include:

- `GET /health`
- `GET /devices` and `GET /devices/{device_id}`
- `GET /stats` and `GET /categories`
- `GET /identity-candidates`
- `GET /discovery-sources` (registered non-mutating discovery sources)
- `GET /command-planners` (registered non-mutating command planners)
- `GET /registry-integrity` (cross-registry consistency and safety audit)
- `GET /device-identity-integrity` (read-only current-device identity consistency audit)
- `GET /vendor-cloud/providers` and `GET /vendor-cloud/inventory` (read-only provider/candidate observability; no provider authentication)
- `GET /adapters` (runtime readiness for probe/state/planner/control surfaces)
- `GET /control-policy`, `GET /control-executors`, `GET /state-providers`, and `GET /security-policy`
- `GET /devices/{device_id}/capability-contract`
- `GET /devices/{device_id}/control-catalog` (read-only planner-backed logical controls)
- `GET /control-inventory` (fleet-wide logical/reviewed control summary)
- `GET /control-review-candidates` (current structural evidence plus human-review status)
- `GET /control-review-decisions` (append-only human-review decision history)
- `GET /control-profile-proposals` (deterministic structural previews from current approved review evidence; no profile creation)
- `GET /control-profile-target-contracts` (read-only canonical target parameter types/ranges for current proposals; no target selection or persistence)
- `POST /control-profile-target-contracts/{proposal_id}/validate` (transient contract validation only; no planning, persistence, profile creation, or device mutation)
- `GET /inactive-control-profiles` (persisted reviewed profiles; always inactive/non-armable)
- `GET /inactive-control-profile-readiness` (read-only current/stale assessment for stored inactive profiles; activation remains unsupported)
- `GET /inactive-control-profile-activation-prerequisites` (read-only prerequisite contract; no activation/arm/grant action)
- `GET /inactive-control-profile-activation-decisions` (append-only human activation-review history; metadata only)
- `GET /inactive-control-profile-promotion-proposals` (deterministic structural promotion previews only; no executable registration)
- `GET /inactive-control-profile-promotion-records` (immutable inert promotion records; never part of the executable registry)
- `GET /inactive-control-profile-promotion-record-readiness` (read-only current/stale assessment for inert promotion records)
- `GET /inactive-control-profile-executable-registration-contracts` (read-only executable-profile candidate shape + registration blockers; no registry mutation)
- `GET /inactive-control-profile-runtime-baseline-bindings` (transient fresh normalized-state binding for candidate required-state keys)
- `GET /dynamic-executable-profiles` (audited dynamic executable-profile registry; entries remain non-armable and outside the execution lookup)
- `GET /dynamic-executable-profile-readiness` (read-only evidence/structure/fresh-baseline revalidation; execution remains unlinked)
- `GET /dynamic-executable-profile-execution-link-prerequisites` (read-only safety contract for dynamic execution-lookup linkage)
- `GET /dynamic-executable-profile-execution-links` (read-only append-only link/unlink audit ledger)
- `GET /dynamic-executable-profile-execution-link-reconciliation` (read-only runtime/ledger/readiness/safety consistency assessment)
- `GET /dynamic-executable-profile-execution-lifecycle` (consolidated read-only registration/readiness/link/quarantine lifecycle status)
- `GET /dynamic-executable-profile-physical-control-prerequisites` (read-only future-transition blockers; physical control remains disabled)
- `GET /dynamic-executable-profile-physical-control-transition-events` (read-only append-only transition-authorization/quarantine-release audit ledger)
- `GET /dynamic-executable-profile-physical-control-transition-state` (read-only current link-bound transition metadata state; stale bindings fail closed)
- `GET /areas` (read-only user-assigned room/zone inventory)
- `POST /devices/{device_id}/probe-adapters` (read-only network probe)
- `GET /devices/{device_id}/adapters/upnp-av/state` (read-only SOAP queries)
- `GET /live-state` and `GET /devices/{device_id}/live-state` (normalized cached state)
- `GET /devices/{device_id}/providers/{provider_id}/state` (provider-neutral read-only state query)
- `POST /devices/{device_id}/command-plan` (dry-run only)
- `PUT /operator/devices/{device_id}/area` (paired operator session + CSRF; registry metadata only)
- `POST /operator/control-review-decisions` (paired operator session + CSRF; review metadata only, never control authority)
- `POST /operator/inactive-control-profiles` (paired operator session + CSRF; registers immutable inactive metadata only)
- POST /operator/inactive-control-profile-activation-decisions (paired operator session + CSRF; activation approval/rejection metadata only)
- `POST /operator/inactive-control-profile-promotion-records` (paired operator session + CSRF; records current promotion evidence only, never executable registration)
- `POST /operator/dynamic-executable-profiles` (paired operator session + CSRF; registers a current baseline-bound `SafeControlProfile`)
- `POST /operator/dynamic-executable-profiles/{profile_id}/execution-link` (paired operator + CSRF; audited lookup linkage only when readiness and every safety gate pass)
- `POST /operator/dynamic-executable-profiles/{profile_id}/execution-unlink` (paired operator + CSRF; audited immediate lookup revocation)
- `POST /operator/dynamic-executable-profiles/{profile_id}/physical-control-transition` (paired operator + CSRF; append-only transition authorization/quarantine-release metadata only; runtime quarantine remains enforced)
- `POST /devices/{device_id}/control-grant` (Bearer + policy scoped; returns short-lived single-use grant)
- `POST /devices/{device_id}/execute` (`X-Control-Grant` required; no direct Bearer execution)
- `GET /observations` and per-device observation history
- `GET /events` and `WS /ws/events`
- `POST /discover`
- `DELETE /devices` (admin bearer token required; disabled when no admin token is configured)

## Mobile quick control

The dashboard has a phone-first **Controls** tab with big switches, dimmer/volume sliders and TV transport buttons (Kasa lights and UPnP-AV renderers). It is off by default. To enable it:

- pair an operator session (HTTPS or localhost) and set `IOT_DISCOVERY_OPERATOR_QUICK_CONTROL_ENABLED=1`
- allow the devices, adapters and operations through the existing `IOT_DISCOVERY_CONTROL_*` scopes, plus a control token and `IOT_DISCOVERY_KASA_WRITE_ENABLED=1` for Kasa
- only `power.set`, `light.set_brightness`, `media.set_volume`, `media.play`, `media.pause` and `media.stop` are accepted; every action is audited and Kasa writes are verified by reading the state back

Quick control skips the prepare/confirm/lease steps of safe-control profiles, so only allowlist devices where an unconfirmed tap is acceptable. LG webOS TVs are read-only.

Automatic scans default to every 60 seconds. Override with `IOT_DISCOVERY_SCAN_INTERVAL`, or disable background scanning with `IOT_DISCOVERY_AUTO_SCAN=0`.

## MCP

The MCP endpoint is available at `/mcp/` and is intentionally AI-agnostic. Current tools are:

- `registry_stats`
- `discovery_sources`
- `command_planners`
- `registry_integrity`
- `device_identity_integrity`
- `vendor_cloud_providers`
- `vendor_cloud_inventory`
- `category_stats`
- `adapter_runtime`
- `control_policy`
- `control_executors`
- `state_providers`
- `search_devices`
- `list_identity_candidates`
- `get_device`
- `get_device_capability_contract`
- `get_device_control_catalog`
- `control_inventory`
- `control_review_candidates`
- `control_review_decisions`
- `areas`
- `plan_command`
- `control_readiness`
- `control_session_profiles`
- `plan_control_session`
- `probe_device_adapters`
- `get_provider_state`
- `get_upnp_av_state`
- `kasa_credential_status`
- `get_kasa_state`
- `get_live_state`
- `list_live_state`
- `get_device_observations`
- `scan_devices`

The MCP surface can discover, inspect, verify, read live state, and plan commands, but it does not expose a mutating execution tool. Command plans remain dry-run only.

## Appliance service

The repository includes `deploy/iot-discovery.service` and a small installer. From the Pi:

```bash
cd /home/iotuser/project-iot-discovery
sudo ./scripts/install-service.sh
```

The service runs as `iotuser`, listens on `0.0.0.0:8080`, starts at boot, stores data under the project `data/` directory, and restarts on failure. The appliance launcher preserves HTTP by default and enables native Uvicorn TLS only when both `IOT_DISCOVERY_TLS_CERTFILE` and `IOT_DISCOVERY_TLS_KEYFILE` are configured; partial or unreadable TLS configuration fails closed at startup.

Background-loop shutdown is bounded: provider tasks are cancelled within a fixed service window, stubborn cleanup receives a second cancellation, and Kasa transport close operations have their own short cleanup deadline so a device transport cannot consume the entire systemd stop timeout.

## Validation

```bash
cd /home/iotuser/project-iot-discovery
source .venv/bin/activate
pytest -q
```

The current suite contains 872 tests covering discovery, identity resolution, BLE privacy handling, OUI enrichment, persistence, categorization, candidate links, capability contracts, adapter probing, read-only UPnP/Kasa verification, vendor-cloud observability, vendor-neutral dry-run command planning, control policy, authorization fail-closed behavior, dashboard serving, MCP lifecycle, WebSocket snapshots, and API behavior.

### Kasa authenticated read-state

Kasa discovery and adapter verification remain credential-free and read-only. For `python-kasa` 0.10.2, IOT-family devices advertising KLAP with `login_version=2` use a narrow local compatibility path that performs fresh credential-free MAC verification before constructing `KlapTransportV2`; all other devices remain on the library's normal transport selection. Optional authenticated Kasa state reads use a fail-closed secret-provider chain: systemd credentials named `kasa_username` and `kasa_password` are preferred, explicit `IOT_DISCOVERY_KASA_USERNAME_FILE` / `IOT_DISCOVERY_KASA_PASSWORD_FILE` secret files are the portable fallback, and direct `IOT_DISCOVERY_KASA_USERNAME` / `IOT_DISCOVERY_KASA_PASSWORD` environment values are retained only for development. Sources are never mixed to complete a partial credential pair. The status API/MCP tool expose only boolean configuration state plus the provider type, never credential values or file paths. Without a complete pair, the state runtime fails before device login/network I/O. A Kasa write executor is implemented separately, but its provider gate defaults closed and does not affect read-only discovery or state paths.

The appliance also pins `tzdata==2026.4` so legacy IANA timezone aliases returned by Kasa firmware (for example `US/Eastern` or `EST5EDT`) resolve consistently even on minimal Linux images that omit backward-compatibility links.

When Kasa credentials are configured, the appliance performs a read-only authenticated metadata reconciliation every 15 minutes by default. The reconciliation refreshes the current Kasa alias/model into source metadata and seeds the normalized last-known state cache without storing raw Kasa payloads. Manual Project iOt Discovery name overrides remain authoritative; otherwise the current authenticated Kasa alias is preferred for display. Set `IOT_DISCOVERY_KASA_METADATA_RECONCILE=0` to disable this loop or `IOT_DISCOVERY_KASA_METADATA_REFRESH_INTERVAL` to change the interval (minimum 300 seconds).

### Vendor-neutral command planning

The dry-run command planner accepts normalized mutation intents without executing them. Kasa smart switches can plan `power.set` with a boolean `on` value, and Kasa dimmers can plan `light.set_brightness` with a 0-100 `brightness` value. Plans identify the selected adapter/protocol and the symbolic provider method that would be required, and the Kasa adapter reports `adapter_implemented=true` while `executor_enabled=false` by default. Every command plan remains `executable=false` because planning never performs mutation. The existing MCP surface exposes `plan_command` only; it does not expose a mutating execution tool.

This planning layer is intentionally separate from execution authorization. Kasa physical mutation additionally requires `IOT_DISCOVERY_KASA_WRITE_ENABLED=1`; policy scopes alone are insufficient. The global control gate, provider gate, scoped Bearer grant issuance, and single-use intent-bound grant must all agree before execution can reach the provider.

### Device control catalog

Each device can expose a read-only control catalog derived from the same immutable command-planner registry used by dry-run planning. `GET /devices/{device_id}/control-catalog` and MCP `get_device_control_catalog` report only operations whose required discovery capabilities are present, including the normalized operation, UI control type, parameter constraints, state key, matched adapter/protocol, executor implementation status, and any reviewed safe-control profiles for that exact device/adapter/operation.

The dashboard uses this catalog to render the device's available logical controls and to populate the dry-run planner dynamically instead of hard-coding vendor-specific option lists. A catalog entry is descriptive only: `generic_execution_exposed` is always false, and an implemented or currently enabled executor does not grant browser/MCP write authority. Physical execution remains limited to explicitly reviewed safe-control profiles and the existing root-arm/operator confirmation boundary.

### Fleet control inventory

`GET /control-inventory` and MCP `control_inventory` aggregate the per-device catalog into a read-only fleet view: total known devices, devices with planner-backed logical controls, reviewed safe-control devices, operation counts, domain counts, and the logical/reviewed operations for each matched device. The dashboard uses the same inventory for Logical controls and Reviewed control metrics and filters. Inventory membership never grants execution authority.

The dashboard also renders a read-only Control Center overview directly from inventory domain counts. Domain cards filter the device registry without network mutation, while device rows show matched control domains, reviewed-profile status, and normalized live-state summaries when available. New control domains appear automatically when future planner-backed capabilities enter the inventory.

### Device areas / rooms

Device overrides now include an optional user-owned `area` field for room/zone organization. SQLite schema v5 adds the column through an in-place migration, so existing device identities and prior override fields are preserved. Rediscovery never overwrites an assigned area because overrides are re-applied after source classification. `GET /areas` and MCP `areas` provide a read-only inventory with assigned/unassigned counts plus logical/reviewed-control counts per area.

The dashboard renders dynamic Area cards, area filters, row badges, and an area editor in device detail. Area assignment is registry metadata only: `PUT /operator/devices/{device_id}/area` requires an HTTPS-backed paired operator session and tab-scoped CSRF but does not require or enable the physical-control broker, root control lease, provider write gate, control credential, or control grant. The broader admin override endpoint remains admin-Bearer protected, and omitting `area` from that request preserves any existing assignment.

### Discovery source registry

Discovery dispatch now uses an immutable source registry instead of a source-specific conditional chain. The registry contains the existing `ble`, `kasa`, `mdns`, `neighbor`, and `ssdp` scanners and records whether each scanner accepts a timeout. All discovery sources are explicitly non-mutating, and runtime dispatch refuses any future registry entry marked mutating. Automatic scans, manual REST scans, and MCP scans resolve their supported source list from the same registry.

`GET /discovery-sources` and the read-only MCP `discovery_sources` tool expose the current catalog. Unknown source IDs fail closed before any scanner runs, and the existing neighbor scanner retains its no-timeout call signature while the other scanners receive the requested timeout.

### Registry integrity audit

Provider registries are continuously inspectable against the canonical adapter catalog through `GET /registry-integrity` and the read-only MCP `registry_integrity` tool. The audit verifies that probe, state-provider, command-planner, and executor adapter IDs are canonical; control executors have matching planners; runtime registry IDs are unique; discovery sources and planners remain non-mutating; and probes/state providers remain read-only. Planned adapters are allowed to have no runtime implementation and are reported separately rather than treated as errors.

### Device identity integrity audit

`GET /device-identity-integrity` and the read-only MCP `device_identity_integrity` tool audit current discovered-device identity without changing registry state. The report flags exact mDNS service tuples attached to multiple device IDs and IPv6 modified-EUI-64 addresses that decode to a MAC uniquely owned by another device as errors. An mDNS-only record with no MAC, BLE, or service identity is reported as a warning rather than automatically merged.

The registry also uses exact mDNS service tuple continuity only after stronger MAC/service-ID/IP matching cannot resolve an observation. A single strong tuple anchor may recover an ambiguous weak mDNS sighting; multiple strong anchors still fail closed. Modified-EUI-64 addresses are pruned only when their decoded MAC is uniquely owned by another device, preserving privacy IPv6 addresses and unknown alternate interfaces.

### Vendor-cloud provider observability

`GET /vendor-cloud/providers`, `GET /vendor-cloud/inventory`, and the read-only MCP tools `vendor_cloud_providers` and `vendor_cloud_inventory` expose vendor-cloud provider maturity/dependency state plus locally identified candidate devices. These surfaces perform no provider authentication, live-view request, raw-media fetch, device mutation, or physical control. The global registry-integrity audit treats unexpected vendor-cloud execution, control, or raw-media exposure as an error.

Blink is currently the only registered vendor-cloud provider. Its provider state remains `experimental_blocked`: candidate identification is supported, `blinkpy` dependency presence/version is observable, but account authentication and Live View are not exposed through Project iOt. Existing legacy Blink mappings require an explicit user-confirmed override marker; Amazon OUI/vendor evidence alone never implies Blink.

### Command planner registry

Command planning now resolves provider adapters through an immutable planner registry instead of a provider-specific conditional chain. The registry maps normalized operations plus required discovery capabilities to the existing `upnp-av` and `kasa-local` transport-plan builders. Planning remains non-mutating. Kasa now has an implemented executor behind an independent provider write gate that defaults disabled.

`GET /command-planners` and the read-only MCP `command_planners` tool expose the catalog. Planner selection fails closed if multiple planners ever match the same device/operation or if a future planner is marked mutating. The adapter runtime matrix also reports `command_planner_implemented` alongside probe, state-reader, and control-executor readiness.

### Adapter runtime readiness

Adapter probing now dispatches through an immutable probe registry instead of provider-specific conditionals. `GET /adapters` retains the existing catalog fields and adds `probe_implemented`, `state_reader_implemented`, `command_planner_implemented`, `control_executor_implemented`, and `control_executor_enabled`, making the difference between implemented code and currently enabled mutation explicit. MCP exposes the same matrix through the read-only `adapter_runtime` tool.

The current matrix shows `kasa-local` and `upnp-av` with implemented probes, state readers, planners, and control executors. `samsung-tv-websocket` has a read-only probe plus a state reader backed only by the anonymous local `/api/v2/` device-information endpoint. `lg-webos-ssap` has a read-only secure-WebSocket endpoint probe plus a certificate-pinned state reader that remains dormant until root-managed credentials are installed. Neither vendor-native TV adapter has a planner or executor. `upnp-av` has no provider-specific gate; `kasa-local` reports `control_executor_enabled=false` unless `IOT_DISCOVERY_KASA_WRITE_ENABLED=1`. Adapters without a registered probe return a read-only `not_implemented` result without network activity.

### Provider-neutral state provider registry

Read-only provider dispatch is centralized behind an immutable state-provider registry. The registry currently contains `kasa-local`, `upnp-av`, `samsung-tv-websocket`, and `lg-webos-ssap`, including the capability/fingerprint each provider matches and a read-only flag. Existing Kasa and UPnP state endpoints retain their original response formats but delegate their network reads and normalization through the shared registry. Background live-state refresh covers Kasa, UPnP AV, Samsung anonymous device-info state, and credential-gated LG SSAP state. Kasa reads are authoritative snapshots; UPnP, Samsung, and LG reads use partial-merge semantics so a successful field does not erase unrelated last-known provider state. Kasa metadata reconciliation remains separate because it serves identity/display metadata rather than generic live state.

Samsung native reads normalize only the power state exposed by `/api/v2/`; that endpoint does not provide volume or transport state. LG SSAP reads normalize volume, mute, power state, and foreground app after an explicitly paired client key is installed. Pairing is never automatic during refresh: if credentials are missing, stale, or rejected, the background reader remains dormant/fail-closed and never creates TV-side trust.

A provider-neutral `GET /devices/{device_id}/providers/{provider_id}/state` endpoint and MCP `get_provider_state` tool return provider-native state alongside normalized values and the updated live-state snapshot. `GET /state-providers` and MCP `state_providers` expose the read-only catalog. No state-provider write operation or mutating MCP tool is registered.

LG webOS SSAP state access is deliberately certificate-pinned and credential-gated. `GET /lg-webos-credential-status` exposes only boolean/source information plus the count and Project iOt device IDs that have per-device credentials; it never returns a client key or certificate value. Read failures expose sanitized numeric SSAP codes (for example, `ssap_error_401`) rather than remote error text. A rejected response cannot populate state values, and unfamiliar power states remain unknown. The runtime registers only an existing key and sends an immutable GET-style allowlist for volume, mute, power state, and foreground app; an invalid key that causes a new TV pairing prompt fails closed instead of silently re-pairing.

Multiple LG TVs use independent systemd credentials keyed by the stable Project iOt device ID. Once any per-device LG credential artifact is present (including an incomplete pair), an LG device without its own credential fails closed before WebSocket connection and does not fall back to the legacy global key. The aggregate credential status counts only pairs containing a nonempty client key and a syntactically valid certificate pin; incomplete or invalid pairs are not reported as configured. Existing single-TV installations can migrate the already-authorized legacy key without exposing it:

```bash
sudo .venv/bin/python scripts/lg_webos_pair.py \
  --adopt-legacy-for-device <project-iot-device-id>
```

Pair additional TVs explicitly by stable device ID, exact IPv4 address, and the previously verified TLS SHA-256 fingerprint:

```bash
sudo .venv/bin/python scripts/lg_webos_pair.py \
  --device-id <project-iot-device-id> \
  --ip <tv-ipv4> \
  --expected-cert-sha256 <verified-sha256>
```

The TV must be physically approved during that one pairing request. The helper uses an unsigned minimal manifest (`READ_APP_STATUS`, `READ_POWER_STATE`, `CONTROL_AUDIO`), stores each returned key and certificate pin as root-owned systemd credentials, regenerates the service credential drop-in, and restarts the service. `--remove-device <device-id>` removes one TV without disturbing the others. If it is the last TV and legacy credential files remain, the helper refuses before deleting anything and directs the operator to `--remove`; `--remove` removes all LG credentials. The helper has no control-command path and never prints a client key.

### Control canary readiness

`POST /devices/{device_id}/control-readiness` and the read-only MCP `control_readiness` tool assess a normalized command intent without minting a grant or executing it. The assessment reports identity/address evidence, fresh normalized current state, desired state, whether a change is actually needed, planner/executor readiness, global and provider gate state, exact device/adapter/operation scope status, and whether the control token is configured. Optional `expected_ip` and `expected_mac` values bind a canary assessment to the operator-selected network identity and fail closed on mismatch.

For operations with a normalized current-state field, stale or missing state blocks canary activation. A request that already matches the fresh current state is also not activation-ready because it would not produce an observable test. `activation_ready=true` means configuration prerequisites are satisfied to proceed to one-time grant issuance; an intent-bound single-use grant is still required before `/execute` can dispatch a physical mutation. The readiness path itself performs no device mutation and is safe to expose through MCP.

The first appliance canary is intentionally pinned to the Office HS200 (`192.168.99.107`, `48:22:54:2e:65:95`). Run `sudo python3 scripts/office_canary.py enable` to arm only that device for `kasa-local` `power.set`. The helper validates the exact registry identity, requires a fresh ON state for the planned OFF test, generates a root-only random `control_token` systemd credential, applies only the exact Office/device/adapter/operation scopes, restarts the service, and rolls back automatically unless the effective policy remains Office-only and readiness becomes clean. It does not mint a grant and contains no execution path.

Run `python3 scripts/office_canary.py status` for a read-only status check. Run `sudo python3 scripts/office_canary.py disable` to remove the canary drop-in and token and restart the service. Control tokens supplied through systemd `LoadCredential=control_token:...` take precedence over the development environment variable and are never returned by status APIs.

### Safe-control session planning

Registered safe-control profiles describe a deliberately reviewed canary intent: exact device ID, expected network identity/model/capabilities, control adapter, normalized operation, target parameters, and expected read-state provider. `GET /control-session-profiles` and the read-only MCP `control_session_profiles` tool expose those profiles without opening any write gate. `POST /control-session-profiles/{profile_id}/plan` and MCP `plan_control_session` combine a profile with fresh normalized state to produce a session plan containing the target plus recovery parameters derived from the captured baseline.

Session planning fails closed on identity mismatch, stale/missing state, provider-source mismatch, unsupported recovery state, or a no-op target. The generic REST/MCP surface has no arm, grant, execute, or disarm operation. Physical activation remains a separately reviewed process. Both the Office HS200 power path and the Laundry Room KS230 brightness/recovery path have been physically canary-validated; the generic REST/MCP planning surface itself remains non-mutating.

Profiles may also declare fresh baseline-state requirements that must match before a canary is armed and be restored during recovery. They are not assumed to remain unchanged while the target mutation is in progress. The Laundry Room KS230 brightness profile is pinned to device ID `2c568630-b1a6-4efb-9b57-15aa91ee4065`, `192.168.99.6`, `9c:a2:f4:b7:30:be`, targets 50% brightness, captures the current brightness as its recovery value, and requires `power.on=false` at baseline and after recovery.

The root-only local CLI `scripts/safe_control_canary.py` can arm only a code-registered profile. It forces a fresh provider read, writes a root-owned session manifest and random control-token credential, opens only the exact session device/adapter/operation scopes needed for both target and recovery, validates the effective policy after restart, and rolls back partial or failed activation. When managed appliance TLS is active, the helper automatically uses loopback HTTPS and verifies the service certificate against the appliance local CA rather than falling back to plaintext. `scripts/safe_control_roundtrip.py` consumes that manifest, uses a separate single-use grant for every target/recovery command, tolerates transient post-write read failures while continuing all recovery commands, and disarms only after the captured baseline state is restored. Baseline requirements are preconditions/recovery targets rather than invariants during a mutation. Neither helper is exposed through REST or MCP.

By default, safe-control arming leaves the dashboard operator broker closed. A root operator may deliberately add `--operator` when arming a reviewed profile, for example `sudo .venv/bin/python scripts/safe_control_canary.py enable laundry-brightness-roundtrip --operator`. That mode adds only `IOT_DISCOVERY_OPERATOR_CONTROL_ENABLED=1` plus the exact registered profile ID to the same managed canary drop-in; the device, adapter, target/recovery operations, provider gate, and root-only control credential remain the existing canary scopes. Pre-activation refuses to overlap an already-enabled operator broker or any external service/drop-in that declares operator-control settings, post-activation rechecks that the managed canary remains the sole broker owner, and `safe_control_canary.py disable` removes both the physical-control scope and operator-broker scope together. Arming still performs no device mutation.

Safe-control activation is ephemeral. New canary credentials and the session manifest live under `/run/iot-discovery-safe-control/`, while the active systemd drop-in lives under `/run/systemd/system/iot-discovery.service.d/`; reboot therefore cannot resurrect an armed control scope. Every arm also creates a transient systemd auto-disable timer with a 900-second default lease. `--ttl <seconds>` may select a lease from 60 through 3600 seconds, for example `--operator --ttl 300`. The same root-managed drop-in publishes only non-secret lease duration/expiry metadata to the service, allowing the broker to deny new actions as soon as the lease expires even before the systemd cleanup restart finishes. Manual `disable` cancels the timer, while timer expiry removes the runtime scope and restarts the service closed. Older managed persistent generic-canary artifacts are never silently reused: new arming refuses them, and the explicit disable path can clean them up safely.

### Local HTTPS foundation

Native HTTPS support is optional and dependency-free beyond the appliance's existing OpenSSL installation. `scripts/generate_local_tls.py` creates a private local CA plus a one-year server certificate under the ignored `data/tls/` directory. The certificate includes the appliance hostname, `<hostname>.local`, and each `--ip` address supplied as subject alternative names. Existing TLS material is never overwritten automatically. Private keys remain local and are excluded by `.gitignore`.

For this appliance, generate material as the service user before enabling TLS:

```bash
cd /home/iotuser/project-iot-discovery
./.venv/bin/python scripts/generate_local_tls.py --ip 192.168.99.129
```

Trust `data/tls/local-ca.crt` on each operator device and verify the printed SHA-256 CA fingerprint through the trusted SSH channel. Only after that trust bootstrap, run `sudo ./scripts/install_local_tls.sh` to install the current unit plus the TLS drop-in and restart the service on the same configured port using HTTPS. `sudo ./scripts/install_local_tls.sh --remove` removes only the TLS drop-in and returns the service to HTTP. The TLS installer never enables operator sessions or any device-control gate.

### Dashboard operator sessions

A separate operator-session foundation authenticates the dashboard without itself granting physical-control authority. It is disabled by default with `IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED=0`. Pairing uses a locally generated, short-lived, single-use random token whose digest is stored in the runtime pairing file. A successful pair issues only an opaque HttpOnly, SameSite=Strict session cookie plus a CSRF token; the browser never receives the long-lived control Bearer credential. Non-loopback pairing requires HTTPS, sessions are client-bound and expire by default after 15 minutes, and all sessions are cleared whenever the service restarts. An operator session alone is never sufficient for physical control: the separately disabled operator broker, exact reviewed profile, root control credential, provider gate, and exact control/recovery scopes must also be active.

The local helper `scripts/operator_pair.py` creates a pairing ticket only when operator sessions have been explicitly enabled. The appliance unit reserves `/run/iot-discovery` as a private runtime directory for ephemeral tickets. When operator sessions are enabled and the dashboard is opened in a secure context, the header exposes a pairing dialog that accepts only that one-time token, stores the returned CSRF value in tab-scoped `sessionStorage`, and keeps the opaque session cookie HttpOnly. The dashboard module has no raw control-grant, Bearer-token, control-credential, or direct-device execution path; when the separately armed operator broker is available it can use only the reviewed profile prepare/confirmation/execute flow.

Appliance operator-session enablement is intentionally separate from both TLS installation and physical-control enablement. After managed TLS is installed, enable the short-lived operator-session surface with:

```bash
cd /home/iotuser/project-iot-discovery
sudo ./scripts/install_operator_sessions.sh
./scripts/install_operator_sessions.sh status
./.venv/bin/python scripts/operator_pair.py
```

The installer requires the managed `tls.conf` plus readable local certificate material, refuses to overwrite an unmanaged operator-session drop-in, and rolls back its own drop-in if the service does not restart cleanly. It sets only the operator-session enable flag plus the 15-minute session and 2-minute pairing-ticket TTLs; it does not modify the global control gate, Kasa write gate, control scopes, or control credential. When the shell has no explicit operator-session setting, `operator_pair.py` reads only the root-managed operator-session drop-in (never the service's full environment) so a normal `iotuser` SSH/Termius shell can generate the one-time ticket. Disable only the operator-session surface with `sudo ./scripts/install_operator_sessions.sh --remove`; managed TLS remains in place.

### Operator safe-control broker

The server contains a deliberately narrow operator control broker for registered safe-control profiles. It is **disabled by default** with `IOT_DISCOVERY_OPERATOR_CONTROL_ENABLED=0` and requires an explicit `IOT_DISCOVERY_OPERATOR_CONTROL_PROFILES` allowlist. No standalone appliance installer enables this broker, so installing TLS and enabling operator sessions alone cannot make a device writable. The root-only safe-control canary helper may enable it only when the operator explicitly arms one reviewed profile with `--operator`, and the same canary disable path removes it again.

A paired operator can inspect the read-only `GET /operator/control-session-profiles/{profile_id}/readiness` surface before any execution path is considered. It reports broker/profile policy, abstract control-credential configuration, global target scopes, provider gate state, deterministic target/recovery operation scopes, the non-secret root-arm lease expiry/remaining time, and blockers without returning any credential, CSRF value, or grant. The dashboard combines this server readiness with the current paired-session state, a Boolean indication that this browser tab still holds its CSRF value, and the fresh safe-control plan. It renders the lease as a live countdown and locally disables the execution action when the window becomes unsafe. The execution button remains disabled unless all of those prerequisites agree.

The dashboard uses a two-step broker handshake. `POST /operator/control-session-profiles/{profile_id}/prepare` requires a valid HTTPS-backed operator session plus its CSRF value, then rechecks the broker allowlist, root-controlled control credential, global control gate, exact device/adapter/operation scopes, provider write gate, fresh device identity/state, every recovery operation, and the active root-arm lease. A new prepare is refused unless the lease has at least the configured operator-confirmation TTL plus a five-second safety margin remaining. If all boundaries are clean, the server issues a random short-lived single-use operator confirmation (30 seconds by default, bounded to 10-120 seconds with `IOT_DISCOVERY_OPERATOR_CONFIRMATION_TTL`). The confirmation is bound to the current operator session, profile, target, captured baseline, recovery sequence, and identity evidence. It is not a control grant.

`POST /operator/control-session-profiles/{profile_id}/execute` requires the same operator session and CSRF value plus `X-IOT-Operator-Confirmation`. The confirmation is consumed on the first execution attempt. Before any provider write, the server forces another fresh provider read and rebuilds the safe-control session; if the prepared fingerprint no longer matches the current baseline or profile state, execution stops and the consumed confirmation cannot be replayed. Only after that check does the server issue and consume the existing intent-bound control grant entirely inside the service. Neither the long-lived control credential nor the internal grant is ever returned to JavaScript.

The dashboard physical-control flow is deliberately `plan -> prepare -> human confirmation -> execute`. The confirmation dialog shows the captured current value, target, and recovery sequence and explicitly states that a successful action remains at the requested target. Recovery commands are attempted only if execution or post-write verification becomes ambiguous or fails, and the original baseline is verified before the broker reports a recovered error. Operator broker execution remains absent from MCP.

`GET /security-policy` reports broker presence/enablement, dashboard operator-control UI presence, confirmation requirement/TTL, explicit profile scoping, session+CSRF requirements, and that control grants are not exposed to the browser. `dashboard_mutating_control_exposed` is true only when the operator broker itself has been explicitly enabled; all underlying root-controlled write gates and exact scopes are still independently required.

### Intent-bound control grants

The long-lived control Bearer token no longer authorizes physical execution directly. The public `/control-grant` route may only use it to mint a short-lived control grant after the current device, adapter, and operation policy scopes are validated and a registered control executor exists. The disabled-by-default operator broker is a separate server-internal grant issuer and never exposes its grant token to the browser. Grants are bound to the normalized command intent, stored only as token hashes in memory, expire after 60 seconds by default (configurable from 5 to 300 seconds), and are consumed on first use. Service restart invalidates every outstanding grant.

`POST /devices/{device_id}/control-grant` accepts the scoped Bearer credential and returns the one-time grant. `POST /devices/{device_id}/execute` accepts only `X-Control-Grant`; it rechecks current policy before dispatch and has no Bearer fallback. Grant secrets are never written to the control audit log. MCP exposes neither grant issuance nor control execution.

### Provider-neutral control execution registry

Physical execution dispatch is centralized behind a provider-neutral executor registry instead of hard-coded adapter branches in the REST route. The registry contains `upnp-av` and `kasa-local`. Kasa execution supports only the allowlisted normalized operations `power.set` and `light.set_brightness`, re-verifies device identity before authenticated access, and remains disabled unless `IOT_DISCOVERY_KASA_WRITE_ENABLED=1`. For legacy KLAP-v2 Kasa devices, state verification uses a fresh authenticated `system/get_sysinfo` query rather than a broad modular refresh. Physical writes use one raw allowlisted command (`system/set_relay_state` or `smartlife.iot.dimmer/set_brightness`) followed by a fresh basic-state read with bounded retries. This avoids KS230 modular-refresh failures observed during canary testing while retaining fresh credential-free identity verification before authenticated access. The registry is visible through read-only `GET /control-executors` and the MCP `control_executors` tool, including implementation and enablement state. Unsupported or disabled execution attempts are fail-closed and auditable.

Kasa write code is present and has been physically canary-validated for `power.set` on the Office HS200 and `light.set_brightness` plus recovery `power.set` on the Laundry Room KS230, but it remains disabled on the appliance outside an explicitly authorized control scope. A Kasa mutation requires the global control gate, the Kasa provider gate, explicit device/adapter/operation scopes, successful single-use grant consumption, and fresh policy validation in the dispatcher. Public grant issuance requires the scoped Bearer credential; the separately gated operator broker may issue and consume an internal grant only after its additional operator-session and profile-policy checks pass.

### Vendor-neutral live state

Project iOt Discovery keeps normalized last-known device state in memory and persists the normalized fields to SQLite so state survives service restarts. Providers map their native values into vendor-neutral keys such as `power.on`, `light.brightness`, `media.volume`, `media.muted`, and `media.transport_state`. Every cached field records its provider, observation timestamp, freshness TTL, age, and fresh/stale status. The cache is available through `GET /live-state`, `GET /devices/{device_id}/live-state`, WebSocket snapshots/events, the dashboard, and the read-only MCP tools `get_live_state` and `list_live_state`.

Authenticated Kasa state and read-only UPnP AV state are refreshed in the background every 120 seconds by default and become stale after 2.5 refresh intervals. Set `IOT_DISCOVERY_LIVE_STATE_AUTO_REFRESH=0` to disable background refresh or `IOT_DISCOVERY_LIVE_STATE_REFRESH_INTERVAL` to change the interval (minimum 30 seconds). Kasa metadata reconciliation also seeds the same cache at startup. UPnP begins after a short startup delay and invokes only the existing read-action allowlist. Successful UPnP fields are merged individually: partial failures preserve the prior observation timestamp for unavailable fields, allowing those values to age naturally into stale state instead of being erased or falsely refreshed. Persisted state keeps its original observation timestamp and freshness TTL, so old values correctly reappear as stale rather than fresh after a restart. Only normalized values, provider IDs, timestamps, and TTLs are stored; raw vendor payloads and credentials are not persisted. No state-changing action is implied by a cached value.

On the appliance, configure credentials interactively with `sudo ./scripts/install-kasa-credentials.sh`. The installer reads the password with terminal echo disabled, writes root-owned `0600` source files under `/etc/iot-discovery/credentials`, installs a systemd `LoadCredential=` drop-in, and restarts the service. The credentials are then delivered to the service through systemd's runtime credential directory instead of long-lived environment variables. Run the same script with `--remove` to remove the Kasa credentials and drop-in. Real credentials should never be pasted into chat or committed to this repository.

## Observation retention and storage

Raw discovery observations are retained for 30 days by default. An hourly background job starts 60 seconds after service startup and processes at most 20 batches of 1,000 rows per run, yielding between batches. Before deleting each batch it aggregates counts and first/last UTC sightings by day, device, and discovery source. Summary creation and raw deletion commit together; an interrupted transaction cannot lose evidence or double-count a retry. Daily summaries are retained for 365 days by UTC day. Records older than that summary window expire entirely. Summary data contains counts and sighting times, not the original observation payloads.

Device identities, names, room assignments, current state, and control audit history are not expired by this job. The Observations metric counts retained detailed rows, not lifetime sightings. The storage panel reports retention, database size, disk space, summarized observations, last cleanup, and warnings. Read-only `GET /storage` returns those metrics plus reusable SQLite space, WAL size, cumulative pruning, and errors; `GET /observation-summaries?device_id=...&limit=100` returns expired-detail daily summaries (limit 1ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬ÃƒÂ¢Ã¢â‚¬Å¾Ã‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€¦Ã‚Â¡ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€¦Ã‚Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â¦ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¡ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€¦Ã‚Â¡ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã¢â‚¬Â¦Ãƒâ€šÃ‚Â¡ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€šÃ‚Â¦ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã¢â‚¬Â¦ÃƒÂ¢Ã¢â€šÂ¬Ã…â€œ1000). Recent detail remains available through the existing history endpoints.

Configuration: `IOT_DISCOVERY_OBSERVATION_RETENTION_ENABLED=0` disables automatic cleanup, `IOT_DISCOVERY_OBSERVATION_RETENTION_DAYS` sets raw days (default 30), and `IOT_DISCOVERY_OBSERVATION_SUMMARY_DAYS` sets summary days (default 365). Invalid values stop startup rather than choosing a destructive fallback. Summary days must be at least raw days; both must be between 1 and 3650. Retention duration is an age policy, not a hard byte cap: unusually high ingestion can still exhaust storage. Low disk warnings trigger below 10% free or 1 GiB; investigate rather than deleting unrelated data automatically.

Schema v6 added summary storage and indexes for age-based cleanup and per-device history; schema v7 subsequently adds only the append-only control-review ledger and its indexes. Existing observations and prior tables are preserved during migration. Back up the database using SQLite's online backup API before deploying. A large initial backlog drains over successive hourly runs. No automatic `VACUUM` is run: freed pages are reused by later inserts, so the file may not immediately shrink. This avoids a large blocking rewrite and extra SD-card writes. Backups and control audits need separate lifecycle management; they are deliberately outside this observation policy.

## Prototype security boundary

### Control review evidence

`GET /control-review-candidates` and the read-only MCP tool `control_review_candidates` list unregistered logical operations with identity pins, baseline freshness/source, recovery commands, and reasons that review is blocked. Code-registered safe-control operations are excluded. Brightness review also requires companion power state so recovery can restore it. Readiness describes evidence for human review, not authorization or guaranteed physical reversibility; no profile is created, no scope is armed, and no command is executed.

Schema v7 adds an append-only `control_review_decisions` ledger. A paired HTTPS operator may record `approved` or `rejected` review metadata through `POST /operator/control-review-decisions` with the existing session+CSRF boundary. Approval requires the candidate to be currently review-ready and requires the browser to submit the exact structural-evidence fingerprint it displayed; changed evidence returns a conflict and must be reviewed again. The fingerprint binds device identity/model, adapter/protocol/capabilities, normalized state source, companion-state requirements, and the ordered recovery command/parameter shape while deliberately excluding transient state values. `GET /control-review-decisions` and MCP `control_review_decisions` are read-only. The queue reports `unreviewed`, `approved`, `rejected`, or `stale` when current structural evidence no longer matches the most recent decision.

A review decision is intentionally not a safe-control profile: ledger responses report `profile_registered=false` and `control_authority_granted=false`, automatic profile creation remains disabled, MCP exposes no review mutation, and the existing code-registered profile/arm/grant/execution boundaries are unchanged. The dashboard may record review metadata only after operator pairing; it does not require or open the physical-control broker.

`GET /control-profile-proposals` and the read-only MCP tool `control_profile_proposals` derive deterministic structural proposal previews only from the latest `approved` decision whose fingerprint still matches a currently review-ready candidate. Each preview carries the approved identity/adapter/operation binding, required capability and state-key set, target parameter-key shape, and ordered recovery command shape. It deliberately contains no concrete target parameters or transient baseline values. Proposal IDs remain stable when transient state changes but structural evidence does not. Rejected, stale, missing, or currently blocked reviews yield no proposal. These previews always report `target_parameters_selected=false`, `profile_registered=false`, ``registration_ready=false``, `automatic_registration_allowed=false`, and `control_authority_granted=false`; no persistent profile table, grant, broker, lease, write gate, or execution path is added.

`GET /control-profile-target-contracts` and MCP `control_profile_target_contracts` bind each current reviewed proposal back to the canonical device control catalog and expose only the target parameter contract: names, types, required flags, numeric bounds, and step. A contract is validation-ready only when exactly one current device/adapter/operation catalog entry exists and its parameter-key shape still matches the reviewed proposal. Shape drift fails closed. This layer performs no target selection or persistence, creates no profile, and grants no control authority.

`POST /control-profile-target-contracts/{proposal_id}/validate` and MCP `validate_control_profile_target` accept hypothetical target parameters for transient validation against that current contract. Validation requires exact JSON types and canonical parameter names, rejects unknown or missing keys, and enforces bounds/steps. It does not invoke the command planner, produce a protocol action, persist a target, register a profile, grant control authority, or mutate a device. A stale or absent proposal has no validation surface.

Schema v8 adds `inactive_control_profiles`, an immutable registry for explicit operator registration of a current approved proposal plus target parameters that pass the same planner-free target-contract validator. Registration stores the approved evidence fingerprint, identity pins, required state keys, canonical target parameters, and recovery-command shape. `GET /inactive-control-profiles` and MCP `inactive_control_profiles` are read-only. Every stored profile reports `active=false`, `armed=false`, `activation_supported=false`, and `control_authority_granted=false`. There is no update, delete, activate, arm, grant, policy-scope, executor-enable, or physical-command endpoint/tool for these profiles; the executable code-registered `_PROFILES` registry remains separate and unchanged.

`GET /inactive-control-profile-readiness` and MCP `inactive_control_profile_readiness` re-evaluate stored inactive profiles against the current approved proposal set and current target contracts. The assessment fails closed if the approved proposal disappears, any stored structural binding drifts, or the persisted target no longer satisfies the planner-free contract validator. A current result is informational only: every result still reports `activation_supported=false`, `activation_performed=false`, `control_authority_granted=false`, and `device_mutation_performed=false`.

`GET /inactive-control-profile-activation-prerequisites` and MCP `inactive_control_profile_activation_prerequisites` describe, without changing, the additional structural, human-approval, authority, execution, and runtime conditions that would have to exist before an inactive profile could ever approach activation. The contract reads current policy/broker/executor/lease state but performs no mutation. Schema v9 adds an append-only activation-approval ledger for inactive profiles. A paired operator may record `approved` or `rejected` metadata only when the submitted SHA-256 fingerprint exactly matches the current immutable inactive-profile evidence; approval also requires the current inactive-profile readiness assessment to pass. The latest exact/current approval can satisfy the human-approval prerequisite, while stale/rejected evidence fails closed. The audited promotion path from the inactive registry into the executable safe-control registry remains intentionally unimplemented, so approval cannot activate, arm, promote, grant, or execute anything. Runtime configuration alone still cannot make an inactive profile activatable; all contracts continue to report `activation_supported=false`, `activation_ready=false`, `activation_performed=false`, and `control_authority_granted=false`.

`GET /inactive-control-profile-promotion-proposals` and MCP `inactive_control_profile_promotion_proposals` derive deterministic structural previews only when an inactive profile is currently ready and its latest activation decision is an exact current approval. The preview binds the inactive profile, approval decision/fingerprint, identity pins, canonical target parameters, and recovery shape into a stable promotion-proposal ID. It does not register an executable profile or expose any mutation tool; every preview reports `executable_profile_registered=false`, `promotion_supported=false`, `promotion_performed=false`, `activation_supported=false`, and `control_authority_granted=false`.

Schema v10 adds `inert_promotion_records`, an immutable append-only metadata registry for explicitly recording a currently recomputed promotion proposal. Recording requires the paired operator + CSRF boundary and rejects stale or duplicate proposal IDs. The stored snapshot remains structurally isolated from the code-registered safe-control `_PROFILES` mapping: it is never executable, linked, armable, activated, granted, or consumed by session planning. REST and MCP listing surfaces are read-only, and no update/delete/register-executable/arm/activate/grant action exists for these records.

`GET /inactive-control-profile-promotion-record-readiness` and MCP `inactive_control_profile_promotion_record_readiness` re-evaluate every inert record against the current promotion proposal set. The assessment fails closed if approval/readiness disappears or any immutable binding drifts, including the deterministic record ID, activation decision/fingerprint, identity pins, target parameters, or recovery shape. A current result is informational only and still reports no executable registration, promotion support, activation support, authority, or device mutation.

`GET /inactive-control-profile-executable-registration-contracts` and MCP `inactive_control_profile_executable_registration_contracts` translate current inert promotion records into deterministic executable-profile candidate shapes. `GET /inactive-control-profile-runtime-baseline-bindings` and MCP `inactive_control_profile_runtime_baseline_bindings` satisfy the technical baseline-binding prerequisite only when every required state key is present, fresh, and sourced from the expected normalized state provider. The binding remains transient until an explicit paired-operator registration request is made.

Schema v11 adds `dynamic_executable_profiles`, an audited append-only registry for real `SafeControlProfile` objects. `POST /operator/dynamic-executable-profiles` is the only registration mutation and requires a paired operator session plus CSRF, a current promotion record, and a fresh runtime baseline binding. Registration persists the exact baseline values into the new profile's `required_state` and binds the profile to the registration contract, promotion record, activation decision, target, identity pins, capabilities, and recovery shape. The registry is intentionally separate from the hard-coded `safe_control_profile()` execution lookup: dynamic entries report `execution_lookup_linked=false`, `active=false`, `armable=false`, `activation_supported=false`, and `control_authority_granted=false`. No dynamic-profile arm, activate, grant, prepare, execute, policy-scope, broker, lease, executor, or device-write path is added. MCP can list the dynamic registry but cannot mutate it.

`GET /dynamic-executable-profile-readiness` and MCP `dynamic_executable_profile_readiness` continuously revalidate each dynamic profile against the current registration contract, activation/promotion evidence, candidate structure, and fresh normalized runtime baseline. Any evidence, structure, freshness, source, or baseline-value drift fails closed. This remains read-only: execution lookup stays unlinked, physical control remains disabled, and no arm/activate/grant/prepare/execute action is introduced.

`GET /dynamic-executable-profile-execution-link-prerequisites` and MCP `dynamic_executable_profile_execution_link_prerequisites` expose the current safety contract for dynamic lookup linkage. Schema v12 adds an append-only `dynamic_execution_link_events` ledger plus paired-operator/CSRF link and unlink actions. Linkage requires current dynamic readiness while global control, explicit scopes, operator broker, control lease, control credential, and the selected provider write gate are all closed. The in-memory lookup bridge is restored after restart only when the latest ledger event is linked, the immutable profile snapshot still matches, current readiness passes, and every safety gate remains closed. Unlink remains available even when readiness becomes stale. MCP can inspect prerequisites and the ledger but cannot mutate linkage. Lookup linkage does not grant device-control authority. A background fail-closed reconciler continuously compares runtime lookup state, latest ledger state, dynamic-profile readiness, and every control-safety gate. Any stale evidence, baseline drift, runtime/ledger mismatch, control credential, enabled provider write gate, broker/lease activation, global control enablement, or populated control scope can only revoke linkage or close the ledger toward unlinked; the reconciler has no auto-link path. Reconciler-driven unlinks are audited when persistence is available, and lookup revocation remains fail-closed even if that audit write fails. REST and MCP expose the reconciliation assessment read-only. `GET /dynamic-executable-profile-execution-lifecycle` and MCP `dynamic_executable_profile_execution_lifecycle` consolidate each dynamic profile into one read-only stage: `registered_stale`, `registered_current`, `ready_to_link`, `linked_quarantined`, or `link_inconsistent`. A healthy linked profile is explicitly reported as quarantined rather than authority-ready: arming/activation is unimplemented, physical-control transitions remain unsupported, and linkage itself grants no device-control authority.

`GET /dynamic-executable-profile-physical-control-prerequisites` and MCP `dynamic_executable_profile_physical_control_prerequisites` expose the remaining boundary before any future physical-control transition. A profile must first be healthy and `linked_quarantined`, while global control, scopes, broker, lease, control credential, and provider write gate remain closed.

Schema v13 adds the append-only `dynamic_physical_transition_events` ledger. A paired operator + CSRF action may record `transition_authorized`, `transition_authorization_revoked`, `quarantine_released`, or `quarantine_restored` metadata for a dynamic profile. Forward authorization/release events bind to the exact current `dynamic_execution_link_events.id` and its evidence fingerprint, so unlink/relink automatically makes prior metadata stale. Release requires a current authorization for that same link. Revocation and quarantine restoration remain available for audit closure even after readiness or safety state changes. `GET /dynamic-executable-profile-physical-control-transition-events`, `GET /dynamic-executable-profile-physical-control-transition-state`, and their MCP equivalents are read-only. Quarantine release is metadata only: runtime quarantine remains enforced, global physical control remains disabled, and no scope, broker, lease, control credential, provider write gate, grant, arm/activation state, or device execution is enabled. Audited arm/activation remains intentionally unimplemented, so `physical_control_transition_supported=false`, `transition_ready=false`, `authority_ready_count=0`, and `control_authority_granted=false` remain the authority boundary. MCP cannot mutate transition metadata.

### Execution boundary

Read-only REST/dashboard/MCP access currently assumes a trusted local network. Mutating device control is disabled by default with `IOT_DISCOVERY_CONTROL_ENABLED=0`; Kasa writes also have an independent default-off `IOT_DISCOVERY_KASA_WRITE_ENABLED=0` gate. The MCP surface does not expose a mutating execution tool.

Destructive admin mutations such as registry clear are fail-closed: if `IOT_DISCOVERY_ADMIN_TOKEN` is not configured, they are disabled; when configured, a matching Bearer token is required. The control Bearer token can only mint an intent-bound single-use grant when control is enabled and the device/adapter/operation scopes match. Physical execution requires that grant through `X-Control-Grant`, rechecks policy, and consumes the grant before provider dispatch. MCP remains non-mutating. Control attempts and grant issuance are audited without storing Bearer tokens or grant secrets.

The current appliance configuration leaves control disabled and has no control token configured, so the execution boundary cannot authorize a state-changing request. A live Office HS200 canary successfully completed ON ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬ÃƒÂ¢Ã¢â‚¬Å¾Ã‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€¦Ã‚Â¡ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã¢â‚¬Â¦Ãƒâ€šÃ‚Â¡ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€¦Ã‚Â¡ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã¢â‚¬Â¦Ãƒâ€šÃ‚Â¡ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã¢â‚¬Â¦Ãƒâ€šÃ‚Â¾ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ OFF ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬ÃƒÂ¢Ã¢â‚¬Å¾Ã‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€¦Ã‚Â¡ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã¢â‚¬Â¦Ãƒâ€šÃ‚Â¡ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€¦Ã‚Â¡ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã¢â‚¬Â¦Ãƒâ€šÃ‚Â¡ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã¢â‚¬Â¦Ãƒâ€šÃ‚Â¾ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ verified OFF ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬ÃƒÂ¢Ã¢â‚¬Å¾Ã‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€¦Ã‚Â¡ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã¢â‚¬Â¦Ãƒâ€šÃ‚Â¡ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€¦Ã‚Â¡ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã¢â‚¬Â¦Ãƒâ€šÃ‚Â¡ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã¢â‚¬Â¦Ãƒâ€šÃ‚Â¾ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ ON ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬ÃƒÂ¢Ã¢â‚¬Å¾Ã‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€¦Ã‚Â¡ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã¢â‚¬Â¦Ãƒâ€šÃ‚Â¡ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€¦Ã‚Â¡ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã¢â‚¬Â¦Ãƒâ€šÃ‚Â¡ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã¢â‚¬Â¦Ãƒâ€šÃ‚Â¾ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ verified ON using separate single-use grants, after which the canary automatically removed its control token/drop-in and returned the appliance to the disabled default state.
