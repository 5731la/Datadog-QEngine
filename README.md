# Datadog-QEngine

Inference-server telemetry for **qengine** (the local LLM inference engine), exported into Datadog.

qengine exposes a Prometheus endpoint at `http://localhost:9393/metrics`. Install the collector directly on the node running qengine, next to the local Datadog agent: it scrapes that endpoint every 15 s and pushes the values as DogStatsD gauges; a dashboard and draft monitors read them back.

## Layout

| Path | What it is |
|------|------------|
| `collector/qengine_exporter.py` | Scrapes `/metrics`, converts counters to per-second rates, sends gauges to the agent on `127.0.0.1:8125`. |
| `collector/qengine-exporter.service` | systemd unit for the exporter (adjust the `ExecStart` path to wherever you place the script). |
| `dashboards/` | Dashboard + monitor JSON payloads to import into Datadog (see below). |

## Metric inventory

Everything arrives tagged `service:qengine`. GPU metrics are additionally tagged `gpu=<n>`.

| Datadog metric (gauge) | Source | Meaning |
|---|---|---|
| `qengine.decode_tokens_per_second` | gauge | decode rate over a 10 s window |
| `qengine.active_sequences` | gauge | sequences currently decoding |
| `qengine.queued_requests` | gauge | requests waiting |
| `qengine.kv_pool_tokens` | gauge | KV pool capacity (tokens) |
| `qengine.kv_used_tokens` | gauge | tokens held in KV pool |
| `qengine.requests_total_rate` | counter→rate | requests/s since last scrape |
| `qengine.prompt_tokens_total_rate` | counter→rate | prompt tokens/s |
| `qengine.cached_tokens_total_rate` | counter→rate | cache-hit prompt tokens/s |
| `qengine.prefill_tokens_total_rate` | counter→rate | prefill tokens/s |
| `qengine.generated_tokens_total_rate` | counter→rate | generated tokens/s |
| `qengine.energy_joules_total_rate` | counter→rate | GPU energy J/s |
| `qengine.gpu_memory_used_bytes` | gauge | VRAM used, per GPU |
| `qengine.gpu_power_watts` | gauge | power draw, per GPU |
| `qengine.gpu_temperature_celsius` | gauge | temperature, per GPU |
| `qengine.gpu_utilization_percent` | gauge | utilization, per GPU |

Counters are emitted both raw (`*_total`) and as a per-second delta (`*_rate`), so dashboards can show absolute totals or instantaneous throughput. Monitors should use the `_rate` series (restart-safe) except where a cumulative value is meaningful.

> [!IMPORTANT]
> The dashboard and monitor queries below target **this collector's** series names (`qengine.*_rate`, `qengine.gpu_*`). If you ingest the same `/metrics` endpoint through a different path (e.g. an Agent Prometheus/openmetrics check), series names and counter handling differ and these queries will return nothing — re-point them at whatever naming your ingestion produces.

## Running the collector

```bash
# one-off / debug
DD_TAGS=service:qengine python3 collector/qengine_exporter.py

# systemd (edit ExecStart path first)
sudo cp collector/qengine-exporter.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now qengine-exporter
```

Requirements: Python 3 (stdlib only), the collector running on the same node as qengine (so `localhost:9393` resolves), and a Datadog agent listening on UDP `127.0.0.1:8125` (override with `DD_AGENT_HOST` / `DD_AGENT_PORT`).

### Tunables (env)

| Var | Default | Purpose |
|---|---|---|
| `QENGINE_METRICS_URL` | `http://localhost:9393/metrics` | scrape target |
| `DD_AGENT_HOST` / `DD_AGENT_PORT` | `127.0.0.1` / `8125` | DogStatsD sink |
| `DD_TAGS` | *(none)* | extra tags, comma separated |
| `POLL_INTERVAL` | `15` | seconds between scrapes |

## Dashboard & monitors

The `dashboards/` directory contains payloads for a Datadog dashboard and five draft monitors. Import them into your own org/account (see commands below).

- **Dashboard** (`dashboards/dashboard.json`): 11 widgets — decode throughput, KV pool used %, requests in flight, token throughput, KV cache utilization, concurrency, GPU temp/power/memory/utilization, per-GPU snapshot table. Every query carries an `$env` template variable (default `*`) so you can filter by environment tag. The first three query-value widgets use the simplified single-formula form (`q1`, `q1 / query1 * 100`, `q1 + q2`) that the Datadog API accepts; multi-formula variants are rejected.
- **Monitors** (`dashboards/monitors.json`): five drafts — exporter offline (no-data detection), request backlog > 8, KV pool > 90% (ratio-based, self-adjusting to pool size), GPU > 85 °C, GPU > 450 W sustained. Publish in the UI after data starts flowing.

### Import via MCP

```js
const fs = require('fs');

// dashboard
const dash = JSON.parse(fs.readFileSync('dashboards/dashboard.json', 'utf8'));
await tool.mcp__datadog_upsert_datadog_dashboard({
  title: dash.title,
  description: dash.description,
  layout_type: "ordered",
  widgets: dash.widgets.map(w => ({ definition: w })),
  telemetry: { enabled: false, intent: "import_qengine_dashboard" }
});

// monitors (created as DRAFTS; review and publish in the UI)
for (const m of JSON.parse(fs.readFileSync('dashboards/monitors.json', 'utf8'))) {
  await tool.mcp__datadog_create_datadog_monitor({
    name: m.name, type: m.type, query: m.query, message: m.message,
    tags: m.tags, options: m.options,
    telemetry: { enabled: false, intent: "import_qengine_monitors" }
  });
}
```

Manually: Datadog → Dashboards → New dashboard → *Import definition*, paste `dashboard.json`. For monitors, create each via the Monitors UI or API with the fields from `monitors.json`.

### Notes

- This org restricts dashboard tag keys to a curated list (e.g. `team:ai` was rejected); tags were omitted from the payload. Add your own if needed.
- The monitors' metric names match what `collector/qengine_exporter.py` emits (`qengine.*_rate`, `qengine.gpu_*`). If you ingest `/metrics` through a different path (e.g. an Agent Prometheus check), re-point the queries at whatever series naming your ingestion produces.

> [!NOTE]
> Nothing shows up until the collector is actually running and the agent has ingested at least one interval. Keep monitors in draft until data flows, then publish.