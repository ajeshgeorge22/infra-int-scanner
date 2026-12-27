# Data model

The tables are defined in [tables.py](../backend/app/database/tables.py), and the
[relationship diagram](diagrams/README.md#database-relationships) shows how they connect.

| Table | Content |
|---|---|
| `environments` | A named system and its threshold changes |
| `connections` | Address and options, encrypted credentials, result of the last test, last collection time |
| `blueprints` | Uploaded text, format, checksum and a short summary |
| `scans` | Status, scope, time window, heartbeat, finding counts, model use. Also the queue |
| `scan_tasks` | One row per source, agent and report, for live progress |
| `scan_events` | Progress messages |
| `evidence` | Observations and declarations with their source, query and time |
| `findings` | Findings with evidence references, corrective measures and their status |
| `finding_marks` | What you said about a finding, one per environment and fingerprint, and what the last scan saw |
| `recommendations` | Actions, merged across findings |
| `reports` | The finished report as JSON |
| `provider_settings` | Model provider choice, without keys |
| `workers` | Heartbeats of worker processes |

## Evidence

| Field | Meaning |
|---|---|
| `ref` | `E-014`, unique within a scan |
| `kind` | `timeseries`, `workload`, `node`, `event`, `log_summary` and others |
| `nature` | `observed` or `declared` |
| `value`, `unit` | Recent average for a time series |
| `data` | Chart points and statistics, or the object's fields |
| `provenance` | Source, connection, exact query or location, assumptions, and whether it is fixture data |

Charts keep a limited number of points. Statistics are calculated from all received samples before points are reduced.

## Comparison between scans

A finding's `fingerprint` combines the kind of issue and the component. Two scans of one environment are compared by
fingerprint: new, resolved or persistent. If the second scan did not have the source or agent that found an issue, the
issue is listed as "not checked again" instead of resolved.

## Status of a finding

| Status | Set by | Meaning |
|---|---|---|
| `open` | Scan | Found, and nobody has said anything about it |
| `acknowledged` | You | Known. It stays active |
| `corrected` | You | Not checked yet. The next scan does that |
| `not_needed` | You | Not a problem here. It stays out of the active findings |
| `confirmed` | Scan | Marked as corrected, checked, and gone |
| `reopened` | Scan | Marked, but still present, back again, or more urgent than before |

A correction is only confirmed when the scan had the source and the agent that found the problem. Otherwise the mark
stays as it is, and the report says why it was not checked.

## Retention

Scans and everything below them are deleted after `SCAN_RETENTION_DAYS` (30 by default, 0 keeps them). The worker
checks regularly. Environments, connections and blueprints stay until you delete them.

## Schema changes

1. Change `tables.py`.
2. In `backend/`, create a migration with `alembic` or by hand in `app/database/migrations/versions/`.
3. Run the tests. One test compares the migrations with the models, and applies and reverts them.
