# Setup

## What you need

| Tool | Needed for | Tested with |
|---|---|---|
| Docker with Compose 2.24 or newer | Everything. Docker Desktop on Windows and macOS, Docker Engine on Linux | Docker 29.10, Compose 5.8 |
| About 3 GB of free memory and 5 GB of disk | Platform and Compose demo | |
| kubectl and [kind](https://kind.sigs.k8s.io/docs/user/quick-start/#installation) | Only the Kubernetes demo, about 2 GB more memory | kubectl 1.36, kind 0.33 |
| Python 3.12 or 3.13, Node.js 22.22 or newer | Only development | Python 3.12, Node 26 |

On Windows, `winget install Kubernetes.kind` and `winget install Kubernetes.kubectl` install the optional tools. The
scripts also find a kind binary in `.tools/bin`.

## Start

Windows PowerShell:

```powershell
.\scripts\platform.ps1 up
```

If Windows blocks the script, use `powershell -ExecutionPolicy Bypass -File scripts\platform.ps1 up`.

Linux, macOS or Git Bash:

```bash
./scripts/platform.sh up
```

The first start creates `.env` with random secrets, builds the images and applies the database migrations. Then open
<http://localhost:3080>. To try it with data, continue with [local-demo.md](local-demo.md).

## Configuration

All settings are in `.env`, and [.env.example](../.env.example) explains each one. Run `up` again after a change.

- `APP_SECRET_KEY` encrypts connection credentials. Keep a copy: without it, stored credentials cannot be read.
- Ports can be changed if they are taken.
- Model providers are described in [llm-providers.md](llm-providers.md).

Less common settings, such as `MAX_SERIES_PER_QUERY` or `AGENT_TIMEOUT_SECONDS`, are listed in
[backend/app/config.py](../backend/app/config.py). Each field can be set with its name in capitals.

### Thresholds

The defaults are in [backend/app/models/policy.py](../backend/app/models/policy.py). Change them for one environment
through the API, for example a slower latency objective for one component:

```bash
curl -X PUT http://localhost:8180/api/v1/environments/<id> -H "Content-Type: application/json" -d '{
  "name": "Production",
  "policy_overrides": {"latency_objective_by_component": {"report-builder": 5.0}}
}'
```

To change them for all environments, set `ANALYSIS_POLICY_FILE` to a YAML file with the same fields. The file must be
mounted into the `backend` and `worker` containers.

## Development

```bash
cd backend
python -m venv .venv
.venv/Scripts/activate          # Linux and macOS: source .venv/bin/activate
pip install -c constraints.txt -e ".[dev]"
export DATABASE_URL=sqlite:///dev.db
python -m app.migrate
uvicorn app.main:create_app --factory --reload --port 8180
python -m app.worker            # in a second terminal, with the same DATABASE_URL
```

```bash
cd frontend
npm ci
npm run dev                     # http://localhost:5173, forwards /api to port 8180
```

In PowerShell, use `$env:DATABASE_URL = "sqlite:///dev.db"`. To save credentials in a connection, `APP_SECRET_KEY`
must be set too. Test commands are in [testing.md](testing.md).
