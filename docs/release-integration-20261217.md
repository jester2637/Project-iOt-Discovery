# Project iOt unified release candidate — December 17, 2026

## Intent

Preserve the running Pi baseline, the vendor-cloud provider framework, Home Assistant/HomeKit integration, safe SQLite backup/retention diagnostics and read-only identity crosswalk, plus the dark dashboard and hardened Ford Lightning telemetry. The dedicated Pi touchscreen retains keyboard, exit, paired operator-session and control-verification behavior; the 800x480 panel has a Lightning tab. The existing Home Assistant kiosk selection/boot behavior is unaffected.

The candidate includes a separately authenticated, opt-in, read-only vehicle MCP endpoint. The ordinary MCP surface is unchanged. The new endpoint returns only the cached energy/range/charging subset with freshness; no location, locks, identifiers, tokens or write tools. Enable only when a scoped secret has been generated and the client can validate the appliance TLS certificate.

## Source lineage and rollback

The live Pi was observed at commit 5e89be659598f292fc84ce7536b97aa9e5a05b43, a local merge of the Phase 2 identity crosswalk and the dark dashboard. A tracked-source-only checkpoint is preserved at checkpoint/pi-live-20261217. Do not commit any live data, untracked files, credentials or backups. The candidate preserves the earlier feature branches as Git ancestry; changes to the production branch should be fast-forward-only.

The candidate does not modify the persistence schema relative to the verified baseline. Still, verify a SQLite-native online snapshot using scripts/phase1_backup_gate.py before deploying, keep the original checkout and service drop-ins recoverable, and never replace or overwrite the live database during routine rollback. No automatic migration of Home Assistant device identities or changes to HomeKit exposure are performed.

## Deployment acceptance

1. Confirm the running commit, health, data path, disk capacity and existing service/drop-ins. Fetch the candidate into a detached worktree, keeping the production code running. Use an isolated temporary database for tests; never point pytest or a second active service at the live data.
2. Dry-run and execute the capacity-gated backup, and inspect quick_check and foreign-key verification. Retain the private backup outside Git.
3. Validate the candidate against the Pi's installed Python/venv and run the suite. If validation is not clean, stop before switching branches.
4. Fast-forward the production checkout only while the service is stopped by an authorized local administrator; restart the service and confirm health, LAN discovery, live-state and both authenticated and anonymous vehicle/read paths. Confirm Home Assistant health/kiosk settings unchanged. Do not enable sample data on production.
5. If health or essential features regress, stop the service, return to the preserved checkpoint checkout and restart. Do not restore a database snapshot unless a separate verified database-recovery procedure is required.
6. Run scripts/ford_link.py as the service user, provide Ford's registered app credentials locally and grant personal read access in Ford's sign-in page. Validate source timestamps, vehicle identity and observed range/charging readings against Ford's app. Ford OAuth/account access must be authorized by the vehicle owner, not automated using guessed credentials.
7. When desired, set a private scoped MCP token and install the opt-in service drop-in. Store the same token in the client's credential manager and verify the restricted tool over HTTPS. An anonymous or incorrect token must fail. Never put this token in a URL or log.

The touchscreen test workflow includes the actual 800x480 resolution. Synthetic CI tests do not prove that live Ford account access or HA state freshness is working; verify them on the appliance before accepting the release.
