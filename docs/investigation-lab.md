# Investigate, change code, measure again

This local lab uses Grafana/Prometheus for trends, Jaeger for request details,
and Docker logs for explanations. It does not send data to Splunk.
The fault-injection query parameters are teaching tools, not production APIs.

## Prepare

```bash
docker compose up -d --build shop inventory grafana
bash scripts/lab-scenario.sh baseline
```

Open:
- Grafana: http://localhost:3001/d/otel-lab (last 15 minutes, refresh 5 seconds).
- Prometheus: http://localhost:9091/graph (paste the queries below).
- Jaeger: http://localhost:16686 (service `shop`, operation `GET /checkout`, Find Traces).
- Logs: `docker compose logs --since 5m shop inventory`.

Each scenario prints the HTTP status, JSON body, and `X-Trace-ID` header. Paste
that ID into Jaeger's trace-ID search to inspect that exact request. Allow
10–15 seconds for telemetry to arrive. If searching by service, select a recent
lookback and choose a trace generated during your scenario.

For every exercise, write down: symptom, suspected cause, supporting span/log,
proposed change, and before/after measurement. Make a prediction before opening
the answer notes below. Only change one thing at a time.

## Exercise 1: A successful app that is too slow

```bash
bash scripts/lab-scenario.sh slow
```

1. Grafana: compare shop and inventory latency. Did the HTTP error rate rise?
2. Prometheus: paste:

```promql
sum by (service_name) (rate(http_server_request_duration_milliseconds_sum[1m]))
/
sum by (service_name) (rate(http_server_request_duration_milliseconds_count[1m]))
```

3. Jaeger: open a slow request. Expand `checkout.prepare`, the outgoing HTTP
   request, and `inventory.lookup`. Which operation consumes the extra time?
4. Logs: search for that trace ID. Successful log messages alone do not explain
   why preparation is slow; the timed spans reveal it.
5. Code: inspect the `should_slow` branch of `checkout()` in `app/service.py`.

Answer: shop intentionally sleeps for 650ms before calling inventory. Inventory
is healthy. For this simulation, remove the unnecessary wait by changing
`time.sleep(PREPARE_DELAY_MS / 1000)` to `time.sleep(0)` in the
`should_slow` branch, then rebuild:

```bash
docker compose up -d --build shop
bash scripts/lab-scenario.sh slow
```

Alternatively, compare without editing source:

```bash
PREPARE_DELAY_MS=0 docker compose up -d shop
bash scripts/lab-scenario.sh slow
```

With the same `slow=1` traffic, the preparation span should become short and
checkout latency should drop by roughly 650ms. Wait a full minute for the old
samples to leave the rate window. In a real app, replace the simulated sleep
with evidence-led work such as removing duplicate computation or optimizing a
query. Caching stock availability would need a freshness strategy; do not blindly
cache changing inventory.

Reset the configuration experiment:

```bash
docker compose up -d shop
```

If you edited the Python sleep call, restore it to
`time.sleep(PREPARE_DELAY_MS / 1000)` and rebuild to repeat.

## Exercise 2: Business rejection versus application failure

Run separately and note the time of each:

```bash
bash scripts/lab-scenario.sh rejected
bash scripts/lab-scenario.sh failure
```

1. Grafana: compare the 409 and 500 response lines. Which affects server errors?
2. Prometheus:

```promql
sum by (http_status_code) (
  rate(http_server_requests_total{service_name="shop",http_route="/checkout"}[1m])
)
```

3. Jaeger: the 409 request reaches `inventory.lookup` and records
   `inventory.out_of_stock`. The 500 request fails in `checkout.prepare` before
   any inventory call. Both may show error span status in this demo; inspect the
   attributes and events rather than assuming every error is an outage.
4. Logs: distinguish `checkout rejected` from `checkout failed intentionally`.
5. Code: inspect the `sku == "missing"` and `should_fail` branches.

Answer: out-of-stock is an expected business outcome; changing its response to
200 merely hides the rejection. The simulated 500 represents a code failure.
Remove the deliberate `if should_fail:` failure block as a coding exercise,
rebuild shop, and repeat the **same** failure command. Expect 200 and an inventory
child span. Restore the block afterward if you want to repeat the exercise.
In a real incident, fix the actual exception and preserve useful error reporting.

## Exercise 3: The downstream service is the cause

```bash
bash scripts/lab-scenario.sh downstream
bash scripts/lab-scenario.sh timeout
```

1. Grafana: look for shop 503s. For downstream failure, inventory returns 500.
   For timeout, shop waits about two seconds before returning 503.
2. Jaeger: follow the shop client span into inventory. On timeout, inventory's
   lookup can continue and eventually return 200 after the caller has given up.
   A dependency's eventual success does not mean the end-to-end request succeeded.
3. Logs: look for `inventory server failure` versus `inventory request failed`
   with a timeout exception.
4. Code: inspect `requests.get()` and its exception/status handling.

Answer: the lab now preserves the distinction: inventory 500 -> shop 503;
missing stock 409 -> shop 409. Previously every non-200 dependency response
became a misleading 409. Keep this fix when adapting the example.

Optimization experiment: fail faster when the dependency exceeds the caller's
latency budget:

```bash
INVENTORY_TIMEOUT_SECONDS=0.3 docker compose up -d shop
bash scripts/lab-scenario.sh timeout
```

Compare the shop duration before/after. Expect about 300ms rather than two
seconds, **but still 503**. A shorter timeout limits waiting; it does not repair
inventory. Run baseline too and verify normal requests still succeed. Real
budgets need normal and tail latency data, connection/read timeout policy,
and load testing. Do not add unlimited retries: they multiply load on an already
struggling dependency. Restore the default:

```bash
docker compose up -d shop
```

## Exercise 4: A misleading error caused by error handling

```bash
bash scripts/lab-scenario.sh not-found 5
```

Expect 404. In `handle_unexpected_error()`, the `HTTPException` check preserves
Flask's HTTP response codes. The original broad handler converted even unknown
URLs into 500s, polluting server-error measurements. As a local coding experiment,
remove that check, rebuild shop, repeat, and observe the false 500 signal.
Restore the check, rebuild, repeat, and confirm 404. This demonstrates why fixing
instrumentation and classification can be as valuable as fixing a slow query.

This route is not `/checkout`, so use the raw counter query or dashboard routes
panel; the checkout-only status/error panels intentionally exclude it:

```promql
http_server_requests_total{service_name="shop",http_route="unmatched"}
```

## Reading results honestly

- Counters reset when a service restarts; use `rate()` before aggregation.
- Old samples remain in one-minute windows after a fix. Compare windows containing
  only the new workload; use trace durations for individual before/after requests.
- No traffic can produce undefined average/P95 latency or error ratios.
- Histogram P95 is an estimate; compare trace durations too.
- `up=1` only means the Collector was scraped, not that checkout is healthy.
- This tiny sequential workload teaches diagnosis, not production capacity.
- The tracing backend is in-memory in this lab; restarting Jaeger loses traces.

## Check whether your Splunk setup can replace these backends

There are three separate checks: product entitlement, your permissions, and
whether your app's telemetry is actually arriving.

1. In Splunk Enterprise/Cloud Platform, open Settings -> Indexes if your role
   permits it. Look for an index whose data type is **Metrics**. Event indexes
   containing JSON with numbers are not automatically metrics indexes.
2. Ask the admin for the metrics index name and search access. With that name,
   select a recent time range and run (replace `YOUR_METRICS_INDEX`):

```spl
| mcatalog values(metric_name) WHERE index=YOUR_METRICS_INDEX
```

An empty result can mean no recent ingestion, wrong index/time range, or missing
permissions; it does not prove the product lacks metrics support. Then query a
known metric using `mstats` with your admin's metric name.
3. Ask whether you have **Splunk Observability Cloud**, specifically
   **Infrastructure Monitoring** and **APM** entitlements and access. APM should
   let you open a service and inspect an actual trace with connected spans.
   Search for your own service and a recent request. Log search results with a
   trace-ID field alone are not evidence of distributed tracing ingestion.
4. Ask for the Collector configuration's metrics/traces exporters and pipelines.
   Check their destinations and verify fresh data in the UI. Existing log
   forwarding or an HEC endpoint alone does not establish APM ingestion.
5. Confirm logs preserve `trace_id` and `span_id` and that any log-to-trace field
   mapping is configured. Never paste tokens or credentials into this lab.

Suggested admin question: "Do we have Splunk Observability Cloud APM and
Infrastructure Monitoring, or only Splunk Enterprise/Cloud Platform log search?
Which metrics index can I query, and can you show me one recent distributed trace
from our application? Are our Collector metrics/traces pipelines configured?"

Official references:
- https://help.splunk.com/en/splunk-cloud-platform/get-data-in/metrics/10.4.2604/introduction-to-metrics/overview-of-metrics
- https://help.splunk.com/en/splunk-enterprise/spl-search-reference/9.3/search-commands/mstats
- https://dev.splunk.com/observability/docs/apm/
