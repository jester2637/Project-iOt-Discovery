# LG credential isolation follow-up ??? October 24, 2026

Base: 65c00c4, feature/vendor-cloud-provider-framework-v36.
Development branch: fix/lg-credential-isolation-20261024.

## Defect and fix

A lone per-device client-key or certificate-pin artifact did not activate
per-device isolation. The runtime could consequently use a legacy systemd,
file, or environment credential for a TV without a complete credential pair.
Isolation now activates when either artifact exists and never falls through
to legacy sources. Aggregate status counts only nonempty keys paired with
valid SHA-256 pins, and identifies per-device mode even when all pairs are
incomplete. A configured status indicates local credential validity, not
successful TV authorization.

Nine regression cases reproduce the old behavior: six incomplete-pair /
fallback-source combinations and three invalid-pair combinations. Each
incomplete-pair test checks both the affected TV and another TV, and verifies
that no WebSocket connection is attempted. Mixed valid/invalid credentials
report only the valid device.

## Production observation and deployment boundary

The production checkout was at 65c00c4 with only the pre-existing untracked
gstshark directory and hailort.log. The active iot-discovery.service process
was PID 471041, started October 23 at 17:37:09 EDT, with zero service restarts.
Health returned OK. The credential-status response still had the older
global-only schema. Thus the checkout and running service are not the same
version; the new per-device code has not been accepted in the live process.

Development used a separate worktree and the existing Python environment.
No service restart, credential changes, database migration, pairing request,
or physical control was performed. Before deploying, reconcile the actual
credential installation with the intended per-device mapping, then perform
a controlled service restart and read-only acceptance of each TV.
Do not widen the existing Office Kasa-only physical control authority.
