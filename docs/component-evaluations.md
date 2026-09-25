# Component Evaluations

Project iOt Discovery prefers mature reusable components when they improve capability without weakening device coverage, safety, or local-first operation.

## Kasa MCP

| Item | Result |
| --- | --- |
| Candidate | `sandeepraju/kasa-mcp` v0.2.0 |
| Role evaluated | Southbound Kasa MCP provider / reference implementation |
| Evaluation date | 2026-09-25 |
| Transport dependency | `tplink-smarthome-api` v5.x |
| Outcome | **KEEP OURS** for transport; **BORROW** interface patterns |

The candidate exposes a concise MCP surface for discovery, device info, power, brightness, color temperature, and realtime energy statistics. Its tool schemas are separated from tool handlers, which is a useful pattern for Project iOt Discovery's own northbound MCP contract.

The candidate documents the legacy Kasa protocol on UDP/TCP port 9999. Local TCP 9999 probes against representative HS200, HS220, KS200M, and KS230 devices on this appliance all returned connection refused. These devices instead advertise authenticated KLAP v2 and are working through Project iOt Discovery's `python-kasa` compatibility path.

Project iOt Discovery therefore keeps its Kasa southbound adapter rather than inserting the candidate MCP as a provider. This preserves full local fleet coverage and keeps identity, normalized capabilities, authorization, audit, and vendor-neutral MCP semantics in one control plane.
