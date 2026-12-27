# Troubleshooting

`scripts/platform status` shows the containers. Read logs with `docker compose logs backend worker`.

| Problem | Cause and solution |
|---|---|
| `required variable APP_SECRET_KEY is missing` | There is no `.env`. Run `scripts/platform init` |
| `port is already allocated` | Another program uses the port. Change it in `.env` |
| PowerShell refuses to run the script | `powershell -ExecutionPolicy Bypass -File scripts\platform.ps1 up` |
| `password authentication failed` after `.env` was deleted | The database still has the old password. Restore `.env`, or run `clean`, which deletes all scans |
| Connection test: cannot connect, address is `localhost` | In Docker, `localhost` is the container. Use `host.docker.internal` |
| Connection test: unauthorized (kind) | The token expired. Run `scripts/platform deploy <app>` again |
| Docker Desktop shows no Kubernetes cluster | kind's nodes are under **Containers**, named `infra-demo-*`. The **Kubernetes** page is only for Docker Desktop's own cluster. See [local-demo.md](local-demo.md#kubernetes-demo) |
| "This kind cluster comes from an older version" | Delete the cluster with the command in the message, then run `kind` again |
| Connection test: certificate error | Enter the CA certificate of the cluster. Turning verification off is only for tests |
| "Stored credentials cannot be decrypted" | `APP_SECRET_KEY` changed. Restore it or enter the credentials again |
| A scan stays "Queued" | The worker is not running. Check `docker compose logs worker` |
| "A scan is already active" | One scan per environment runs at a time. Wait or cancel it |
| A scan is "Partly complete" | A source or agent failed. The scan page and the report's data coverage say which |
| The report lists missing metrics | Your system does not expose them, or uses other names. See [connectors.md](connectors.md#prometheus) |
| No findings although something is wrong | Check that the time range covers the problem, then the data coverage |
| A corrected finding is still reported | Measurements from before the change may be in the time range. Choose one that starts after it |
| **Nodes** says that a scan has no statistics | An older version made that scan. Run a new one |
| A provider cannot be selected | Its key is missing in `.env`. Add it and run `up` again |
| "Built-in wording" although a model is selected | The model failed or its text did not match the data. The report's limitations say why |
| Ollama cannot be reached | It must listen on more than `127.0.0.1`. See [llm-providers.md](llm-providers.md#notes) |
| Elasticsearch stops while starting | It needs about 1 GB of free memory for Docker. On Linux it may also need `vm.max_map_count=262144` |
| `kind load` fails with "content digest not found" | Build again with the script, which creates a single-platform image |
