# Component Evaluations

Project iOt Discovery prefers mature reusable components when they improve capability without weakening device coverage, safety, or local-first operation.

## Kasa MCP

| Item | Result |
| --- | --- |
| Candidate | `sandeepraju/kasa-mcp` 0.2.0 |
| Role evaluated | Southbound Kasa MCP provider |
| Evaluation date | 2026-09-25 |
| Outcome | **KEEP OURS** |
| Test mode | Localhost-only MCP HTTP, read-only tools only |
| Fleet coverage | 0 of 18 devices discovered |

Direct `get_device_info` tests against representative HS200, HS220, KS200M, and KS230 devices all attempted TCP port 9999 and returned connection refused. The current site firmware advertises authenticated KLAP v2 instead, which the Project iOt Discovery `python-kasa` compatibility path supports.

The candidate MCP remains useful as an interface/reference implementation, but it is not suitable as the primary Kasa transport for this appliance. Project iOt Discovery keeps Kasa MCP capability northbound through its own MCP server, while device access remains behind the normalized adapter, authorization, and audit boundaries.
