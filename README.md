# OpenTelemetry Observability Lab

A hands-on playground for learning how to investigate a distributed application
with **traces, metrics, and correlated logs**. Run the whole stack locally, create
predictable failures, follow the evidence, and measure what changes after a fix.

This is for developers learning observability and anyone who wants a small,
readable example of Python instrumentation. Basic HTTP and terminal familiarity
are enough; prior OpenTelemetry, PromQL, and Grafana experience is optional.

## What you will learn

- Follow one checkout across two services using propagated trace context.
- Combine Flask/Requests auto-instrumentation with manual business spans.
- Read request counters and latency histograms using PromQL.
- Connect a Grafana symptom to a Jaeger trace and matching application logs.
- Distinguish business rejections, application failures, and dependency timeouts.
- Change a delay or timeout, then compare the same workload before and after.

**Suggested route:** start the stack below, run the three-minute traffic demo,
work through the guided tour, then try the
[investigation and code-fix exercises](docs/investigation-lab.md).
Allow about 15 minutes for a first tour and 45–60 minutes for the exercises.
Image downloads and the first build may take additional time.

You will run two Python services:

```text
curl / traffic scripts
        |
        v
   shop :8080 ---- HTTP + trace context ----> inventory :8081
        |                                         |
        +---------------- OTLP -------------------+
                           |
                    OTel Collector
                     /     |      \
                traces   metrics   logs
                  |        |        |
                Jaeger     |     debug exporter
                           |     (Collector stdout)
                     Prometheus
                           |
                        Grafana ----> Jaeger data source
```

Both services export traces, metrics, and logs to the Collector over OTLP gRPC.
Prometheus **pulls** metrics from the Collector; Jaeger receives exported traces.
Grafana queries those backends. Logs remain visible in container output and the
Collector debug pipeline; this lab does not include a searchable log database.

The important idea is that your application emits vendor-neutral telemetry. The Collector receives it, optionally enriches or samples it, and forwards it to whichever backends you choose. You can swap Jaeger and Prometheus for a hosted observability platform later without rewriting the application instrumentation.

## What OpenTelemetry is

OpenTelemetry, usually shortened to OTel, is an open-source, vendor-neutral framework for producing, transporting, and exporting observability data:

- **Traces** answer: “What happened during this request, and where did time go?” A trace is made of connected **spans**. In this lab, a checkout trace contains the `shop` request, a manual `checkout.prepare` span, and an outgoing HTTP span to `inventory`.
- **Metrics** answer: “How is the system behaving over time?” Counters, histograms, and gauges are useful for request rate, error rate, latency, saturation, and business activity.
- **Logs** answer: “What did the application say happened?” OTel can correlate logs with the active trace and span so a log line can lead you back to the exact request path.

OTel is not a storage system, dashboard, or alerting product. It is the common instrumentation and transport layer between your software and those products. That separation is why it is widely used: teams can standardize instrumentation across languages and services while retaining flexibility about where telemetry is stored.

## Start the lab

Requirements: Docker Engine with Docker Compose v2 (Docker Desktop includes
both), `curl`, and Bash for the traffic scripts. Start Docker before continuing.
Python and uv are only needed for the optional local development workflow.

Clone this repository, enter its directory, then run the commands below.
The host ports used are `8080`, `8081`, `4317`, `4318`, `8889`, `13133`,
`16686`, `9091`, and `3001`; they must be available.

```bash
docker compose up --build
```

In another terminal, create a few different requests:

```bash
# A normal checkout: one trace crossing two services.
curl "http://localhost:8080/checkout?item=keyboard"

# A slow checkout: useful for finding latency in the trace waterfall.
curl "http://localhost:8080/checkout?item=keyboard&slow=1"

# An inventory failure: useful for following an error across services.
curl "http://localhost:8080/checkout?item=missing"

# A request that fails inside the shop service.
curl "http://localhost:8080/checkout?item=keyboard&fail=1"
```

Open these pages:

- [Jaeger](http://localhost:16686) — search for service `shop`, then open a trace.
- [Prometheus](http://localhost:9091) — try `shop_orders_total` or search for metrics beginning with `shop_`.
- [Grafana](http://localhost:3001) — the learning dashboard and Prometheus/Jaeger data sources are preconfigured; no login is required.
- [Shop health](http://localhost:8080/healthz)
- [Inventory health](http://localhost:8081/healthz)

The Collector also exposes a health endpoint at [localhost:13133](http://localhost:13133).

Stop everything with `Ctrl-C`, or run `docker compose down` in another terminal.

## Reproduce a specific symptom

For a single request, run `bash scripts/lab-scenario.sh baseline 1`.
Replace `baseline` with any scenario below; omit the count to send 30 requests.
The script prints the HTTP status, body, and `X-Trace-ID` so you can find the
exact request in Jaeger.

| Scenario | Expected shop status | What to look for |
| --- | --- | --- |
| `baseline` | 200 | Connected shop and inventory spans |
| `slow` | 200 | About 650 ms added inside `checkout.prepare` |
| `rejected` | 409 | Missing stock and `inventory.out_of_stock` event |
| `failure` | 500 | Shop failure before an inventory call |
| `downstream` | 503 | Inventory returns 500; shop reports dependency failure |
| `timeout` | 503 | Shop gives up after about 2 s; inventory may finish later |
| `not-found` | 404 | Unknown route retains its HTTP status |

These outcomes use the default configuration. The stock count is randomly
simulated; there is no database, payment system, or persistent order state.

## A guided tour

### 1. Read a trace as a request story

In Jaeger, search for `shop`, open a recent trace, and look for:

1. The inbound Flask span for `/checkout`.
2. `checkout.prepare`, a manually created span around application work.
3. The outgoing HTTP span from `shop` to `inventory`.
4. The child server span in `inventory`.
5. Span attributes, events, status, and duration.

The nested bars are the practical payoff of distributed tracing: instead of guessing which service made a request slow, you can see the critical path.

### 2. Learn Prometheus with a working dashboard

Open [the Grafana learning dashboard](http://localhost:3001/d/otel-lab).
It is also the Grafana home page. It includes traffic, status codes, average and
P95 latency, server error percentage, checkout attempts, scrape health, and routes.
The dashboard is provisioned from `grafana/dashboards/otel-lab.json` at startup.
To apply this setup to an already running lab:

```bash
docker compose up -d grafana
bash scripts/demo-traffic.sh
```

The demo runs for three minutes: one minute of normal checkouts, one of slow
checkouts, then one of 500 failures and 409 inventory rejections. Repeat it to
compare patterns, or run `bash scripts/demo-traffic.sh 360` for two cycles.
Stop early with Ctrl-C. It requires Bash and curl on your Mac. It only calls the
local shop app; `SHOP_URL` can override the default address.

Expect metrics within 10–15 seconds. Rate queries need at least two scraped
samples. Select **Last 15 minutes** and a **5s** refresh in Grafana.
The slow phase should raise shop latency while inventory stays comparatively
fast. The failure phase changes status codes and server error percentage.
The panels explain their queries: panel menu → **Inspect → Query**.

#### What you are querying

The app records measurements → the Collector exposes them → Prometheus scrapes
those measurements every five seconds and stores their history → Grafana queries
Prometheus to draw charts. PromQL is the language used for those queries.

A metric is a named measurement. Labels describe it. Each distinct combination
of metric name and labels is a separate time series. For example,
`http_server_requests_total{service_name="shop",http_status_code="200"}`
selects the shop's successful-request counters, potentially split by route.
A counter grows as events happen and resets when its process restarts.

Open [Prometheus](http://localhost:9091/graph), paste one query at a time into the
expression box, and click **Execute**. Start with **Table** to inspect labels
and current values, then **Graph** to see values over time. Use these in order:

```promql
# Is the Collector metrics endpoint reachable? 1 = yes, 0 = no.
up{job="otel-collector"}

# Raw counters: how many requests each label combination has recorded.
http_server_requests_total

# Filter to one service and one route.
http_server_requests_total{service_name="shop",http_route="/checkout"}

# Convert counters into average requests per SECOND over the last minute.
rate(http_server_requests_total{service_name="shop"}[1m])

# Combine routes/statuses into one line per service.
sum by (service_name) (rate(http_server_requests_total[1m]))

# How many checkout attempts happened in the last five minutes?
sum(increase(shop_orders_total[5m]))

# Which status codes is checkout returning?
sum by (http_status_code) (
  rate(http_server_requests_total{service_name="shop",http_route="/checkout"}[1m])
)

# Estimate P95 latency in milliseconds for each service.
histogram_quantile(0.95,
  sum by (le, service_name) (
    rate(http_server_request_duration_milliseconds_bucket[1m])
  )
)
```

Read `sum by (service_name) (rate(http_server_requests_total[1m]))` from the
inside out: select request counters, inspect their last minute, calculate their
per-second growth, then add them together while retaining one group per service.
A value of `0.5` means about one request every two seconds. Use `rate()` before
`sum()` so each process's counter resets can be handled correctly.

`increase()` estimates a count over a window; fractional results are normal
because Prometheus extrapolates between scrapes. A histogram groups durations
into buckets; `le` is each bucket's upper bound. Preserve `le` when aggregating
buckets for `histogram_quantile()`. P95 is an estimated duration within which
95% of the requests completed; it is not an average.

If a query is empty, first run `up`, then `http_server_requests_total`, inspect
labels, and generate traffic. A status-specific series may not exist until that
status occurs. With no recent requests, rate is zero and latency/error ratios
can be undefined. The `up` metric checks scraping, not shop availability.
The custom app metrics have `service_name`; some auto-instrumented metrics use
`job` instead. These dashboard queries use the custom metrics verified in this lab.

### 3. Notice logs and trace correlation

The Python services write logs to stdout and export those same log records through OTLP. The logging formatter includes `trace_id` and `span_id` when a request is active. In the Compose output, find a log line from a checkout and use its trace ID to locate the same request in Jaeger; the Collector's debug exporter also receives the log record.

The Collector's `debug` exporter also prints received telemetry. That is intentionally noisy: it lets you see that the Collector is receiving data before you add a production backend.

## Try these exercises

1. Add a `customer.plan` attribute to the `checkout.prepare` span. Refresh the trace in Jaeger and inspect the span tags.
2. Add a span event such as `payment.authorized` with an amount attribute. Think about which attributes are safe to record and which would be sensitive.
3. Run the slow checkout ten times and compare the normal and slow traces. Then write a Prometheus query for a 95th-percentile latency alert.
4. Change the inventory service to return a 500 instead of a 409. Observe how the error status appears in both services' spans.
5. Add a second exporter to the Collector. This is the production pattern: applications send to a nearby Collector, and the Collector fans telemetry out to multiple destinations.
6. Remove the manual `checkout.prepare` span and compare the trace. Auto-instrumentation is fast to adopt, while manual spans capture business-level work that libraries cannot infer.

## Production mental model

Start with the questions you need to answer, then choose signals:

| Question | Primary signal | Typical examples |
| --- | --- | --- |
| Is the service available? | Metrics | request rate, error rate, latency |
| Why was this request slow? | Traces | downstream calls, queue time, database spans |
| What exactly happened? | Logs | validation failures, deployment messages, exception details |
| Can I connect the evidence? | Context propagation | trace ID and span ID across service boundaries |

Good teams usually begin with the “golden signals” — latency, traffic, errors, and saturation — then add traces for investigation and logs for detail. They also control cardinality, avoid secrets and personal data, batch exports, set resource attributes such as service name and deployment environment, and use a Collector so application code does not need to know every backend.

## Project map

```text
app/
  service.py             One small app that runs as shop or inventory
  Dockerfile             uv-based Python container build
collector/
  otel-collector.yaml    OTLP receiver, batch processor, and exporters
prometheus/
  prometheus.yml         Scrapes the Collector's Prometheus endpoint
grafana/
  dashboards/otel-lab.json  Learning dashboard with explanatory panels
  provisioning/          Preconfigured dashboard and data sources
scripts/
  demo-traffic.sh        Repeating normal / slow / failure traffic
  lab-scenario.sh        Target one reproducible investigation scenario
docs/
  investigation-lab.md   Exercises, answer notes, and before/after checks
pyproject.toml           Python project and dependency declarations
uv.lock                  Resolved dependencies shared by local and Docker builds
docker-compose.yml       Services, ports, and experiment defaults
```

## Learn more

- [OpenTelemetry documentation](https://opentelemetry.io/docs/)
- [OpenTelemetry concepts](https://opentelemetry.io/docs/concepts/)
- [OpenTelemetry Collector configuration](https://opentelemetry.io/docs/collector/configuration/)
- [Python getting started guide](https://opentelemetry.io/docs/languages/python/getting-started/)


## Hands-on investigation and code-fix lab

Follow [the guided investigation lab](docs/investigation-lab.md) for slow code,
business rejections, application failures, downstream errors/timeouts, and a
misleading 500 caused by error handling. Each exercise connects Grafana,
PromQL, Jaeger spans, logs, a code change, and a before/after verification.
It also includes steps to check your Splunk metrics and APM capabilities.

## Python development with uv

Shop and inventory share one root-level uv project because they run the same
`app/service.py` with different environment variables. Python 3.12 is selected
in `.python-version`; dependencies are declared in `pyproject.toml` and resolved
in `uv.lock`. Docker builds use the same lockfile.

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then run:

```bash
uv sync --locked
```

To run both Python services locally, first start their telemetry backends:

```bash
docker compose up -d otel-collector jaeger prometheus grafana
```

Run each service in a separate terminal from the repository root. Stop the
Compose shop/inventory containers first if they already occupy ports 8080/8081:

```bash
docker compose stop shop inventory
SERVICE_NAME=inventory PORT=8081 uv run --locked python app/service.py
```

```bash
SERVICE_NAME=shop PORT=8080 INVENTORY_URL=http://localhost:8081 uv run --locked python app/service.py
```

The app defaults to sending OTLP to `http://localhost:4317` outside Docker.
Alternatively, run the entire lab with `docker compose up -d --build`.

Manage dependencies from the repository root:

```bash
uv add <package>
uv remove <package>
uv lock --check
```

Commit both `pyproject.toml` and `uv.lock` when dependencies change. The local
`.venv` is ignored by Git and excluded from the Docker build context.


## Configuration you can experiment with

| Setting | Default | Purpose |
| --- | --- | --- |
| `PREPARE_DELAY_MS` | `650` | Shop delay when `slow=1` is requested |
| `INVENTORY_TIMEOUT_SECONDS` | `2` | Timeout passed to the shop's inventory HTTP request |
| `SHOP_URL` | `http://localhost:8080` | Target for either traffic script |
| `SERVICE_NAME` | `shop` | Chooses the Python service role; Compose sets both roles |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `http://localhost:4317` locally | OTLP destination; Compose uses `otel-collector:4317` |

For example, remove the simulated preparation delay while keeping the same
request pattern:

```bash
PREPARE_DELAY_MS=0 docker compose up -d shop
bash scripts/lab-scenario.sh slow 5

# Restore the Compose default.
docker compose up -d shop
```

Request parameters also let you inject inventory delay (`inventory_delay_ms`,
clamped to 0–3000 ms by inventory) and failure (`inventory_fail=1`).
See the investigation guide for how to interpret those experiments.

## Troubleshooting

| Symptom | Check or action |
| --- | --- |
| Cannot connect to the Docker daemon | Start Docker Desktop or your Docker Engine, then retry `docker compose ps`. |
| Port is already allocated | Stop the conflicting service or change the host side of the relevant Compose port mapping; adjust the URLs you use. |
| First request fails during startup | Run `docker compose ps` and `docker compose logs --tail=100`; `depends_on` sets startup order but does not wait for readiness. Retry once services are ready. |
| Grafana panels are empty | Generate traffic, wait 10–15 seconds, choose Last 15 minutes, then check `up{job="otel-collector"}` in Prometheus. |
| Jaeger has no traces | Generate a checkout, check Collector/shop logs, and search for `shop` with a recent lookback or paste the response's trace ID. |
| Configuration changes do not appear | Recreate the affected service with `docker compose up -d SERVICE`; use `--build` when application code changes. |

Useful commands:

```bash
docker compose ps
docker compose logs --tail=100 shop inventory otel-collector
docker compose logs -f shop inventory
```

## Resetting and sharing the lab

```bash
# Stop and remove lab containers and their network.
docker compose down

# Rebuild application images and start a fresh session.
docker compose up -d --build
```

Jaeger uses in-memory trace storage. Prometheus and Grafana have no persistent
host data volumes configured here; do not rely on telemetry surviving container
removal/recreation. The provisioned dashboard remains in the repository.

This stack is intended for a trusted local learning environment. It uses Flask's
development server, unauthenticated Grafana viewing, plaintext OTLP, and exposed
host ports bound to `127.0.0.1` for local access only. Keep those loopback
bindings when adapting the Compose file, and do not expose the lab through
public tunnels or proxies. Keep it off public networks. A production adaptation
needs authenticated access, TLS, persistent storage, retention and sampling
policies, and bounded metric labels. In particular, the lab records the supplied
item as a metric label: use a small fixed set of items during experiments rather
than arbitrary IDs or personal data.

To share an experiment, include the scenario command, any configuration changes,
the observed status and latency, and the span or query that supports your finding.
Never include credentials or sensitive request data in telemetry or commits.
