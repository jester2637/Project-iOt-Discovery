# LG read-state checkpoint - October 27, 2026

## Production pairing accepted

Production base: 76c6070, feature/vendor-cloud-provider-framework-v36.
Both independent device credentials were loaded after the user's pairing
helper restarted iot-discovery.service, PID 513014, October 27 13:28:28 EDT.
Credential status reported systemd_credentials_per_device and count 2.

- 75-inch 75UT8000AUA: fc5efa10-bfed-4dce-8db7-e60973582971,
  192.168.99.149, MAC 34:e6:e6:a7:4f:8c.
  Existing authorization was adopted successfully; audio reads were verified
  after adoption. A later read following the second TV's pairing timed out;
  simultaneous post-restart acceptance of both TVs remains unverified.
- 55-inch 55QNED75BAA: 08c1d214-28be-4c59-9a30-9213538e81f2,
  192.168.99.156, MAC ec:31:11:53:56:36.
  Independent pairing succeeded and fresh audio reads were verified afterward.

The two TVs presented the same TLS certificate fingerprint. The fingerprint
alone is therefore not a unique TV identity; retain stable device IDs,
separate client keys, and registry MAC/IP evidence.

Identity diagnostics: 103 devices, zero errors/warnings.
Only the existing Office Kasa HS200 remains authorized for physical writes.
No TV power, volume, app, or other physical command was sent.

## Follow-up implementation

The old runtime discarded all remote read error details as RuntimeError.
It also treated every unfamiliar nonempty power state as on, and could
normalize a payload even when returnValue was false.

The updated runtime retains only bounded numeric SSAP error codes, uses a
generic request_failed identifier otherwise, and never publishes arbitrary
remote error text. A rejected payload cannot populate normalized values.
Only known power states become booleans; unknown states remain unknown.
The pairing helper uses systemctl --no-pager to avoid blocking in a viewer.

A separate process running the updated module under iotuser used the service's
already-loaded runtime credentials in memory for one read-only check of .156.
Registration and audio reads succeeded; power and app returned ssap_error_401.
This confirms selective read rejection, not a general pairing failure.
It does not establish whether the TV requires different permissions or rejects
those interfaces for another reason. No credential or manifest change was made.

Fifteen added regression cases cover known/unknown power states, numeric and
unclassified remote errors, rejected payloads, preserved successful fields,
socket closure, and exclusion of arbitrary remote text. Eight reproduced
failures against the prior implementation. The focused LG suite passed 48 tests.

The updated module was tested independently; deployment still requires the
production service to restart after its checkout is updated.
Full-suite-validation:-872-tests-passed-on-the-Pi.-git-diff-check-passed.
