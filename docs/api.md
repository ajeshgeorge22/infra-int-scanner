# API

The dashboard uses only this API. Interactive documentation is at <http://localhost:8180/docs>, and the OpenAPI
description at `/openapi.json`. All paths below start with `/api/v1`, except the first two.

| Method and path | Purpose |
|---|---|
| `GET /health` | The process runs |
| `GET /ready` | Database reachable and up to date |
| `GET /meta` | Agents, connector types, metric keys, categories and priority definitions |
| `GET, POST /environments` | List, create |
| `PUT, DELETE /environments/{id}` | Change name and thresholds, or delete with all its scans |
| `GET, POST /connections` | List, create |
| `PATCH, DELETE /connections/{id}` | Change, enable, disable, remove |
| `POST /connections/{id}/test` | Try the connection |
| `GET, POST /blueprints`, `DELETE /blueprints/{id}` | List, upload (multipart field `file`), delete |
| `POST /scans` | Start a scan. Returns 202, or 409 if one is already active for the environment |
| `GET /scans` | List. Filter with `environment_id`, `status`; sort with `sort`, `order` |
| `GET /scans/{id}` | Status, tasks and progress messages |
| `GET /scans/{id}/events` | Live progress as server-sent events |
| `POST /scans/{id}/cancel` | Cancel |
| `GET /scans/{id}/evidence` | Evidence. Repeat `ref` to select items |
| `GET /scans/{id}/nodes` | Statistics, workloads and chart points of every node |
| `GET /scans/{id}/map` | Components and relationships |
| `GET /scans/{id}/report` | `format=json` or `markdown`; `download=true` for a file |
| `GET /scans/compare` | `base` and `target` are scans of the same environment |
| `GET /findings` | Filter with `scan_id`, `environment_id`, `category`, `priority`, `status`, `resource`, `min_confidence` |
| `PATCH /findings/{id}` | Set `status` to `open`, `acknowledged`, `corrected` or `not_needed`, with an optional `note`. The next scan checks it |
| `GET /overview` | Data of the overview page |
| `GET, PUT /provider`, `POST /provider/test` | Model provider, without keys |

## Example

```bash
API=http://localhost:8180/api/v1
curl -s $API/environments                      # find the environment ID
curl -s -X POST $API/scans -H "Content-Type: application/json" \
  -d '{"environment_id": "<id>", "connection_ids": ["<id>"], "time_range_minutes": 15}'
curl -N $API/scans/<scan id>/events            # follow the progress
curl -s "$API/scans/<scan id>/report?format=markdown"
```

`agents` selects agents by name and defaults to all. `profile` is `auto`, `llm_inference`, `video_streaming`,
`microservices`, `data_processing` or `general`.

## Errors

Every error has the same form. `request_id` also appears in the server log.

```json
{ "error": { "code": "scan_already_active", "message": "…", "details": null, "request_id": "…" } }
```

There is no authentication. Do not expose the API to a network; see [limitations.md](limitations.md).
