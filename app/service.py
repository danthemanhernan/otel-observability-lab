import json
import logging
import os
import random
import time
from typing import Any

import requests
from flask import Flask, jsonify, request
from opentelemetry import metrics, trace
from opentelemetry._logs import set_logger_provider
from opentelemetry.exporter.otlp.proto.grpc._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.flask import FlaskInstrumentor
from opentelemetry.instrumentation.logging import LoggingInstrumentor
from opentelemetry.instrumentation.requests import RequestsInstrumentor
from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Status, StatusCode
from werkzeug.exceptions import HTTPException

SERVICE_NAME = os.getenv("SERVICE_NAME", "shop")
PORT = int(os.getenv("PORT", "8080"))
INVENTORY_URL = os.getenv("INVENTORY_URL", "http://localhost:8081")
# Lab knobs: compare a slow path with an optimized path without changing traffic.
PREPARE_DELAY_MS = float(os.getenv("PREPARE_DELAY_MS", "650"))
INVENTORY_TIMEOUT_SECONDS = float(os.getenv("INVENTORY_TIMEOUT_SECONDS", "2"))

OTLP_ENDPOINT = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4317")


def configure_telemetry() -> tuple[Any, Any]:
    resource = Resource.create(
        {
            "service.name": SERVICE_NAME,
            "service.version": "0.1.0",
            "deployment.environment": "local-lab",
        }
    )

    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=OTLP_ENDPOINT, insecure=True))
    )
    trace.set_tracer_provider(tracer_provider)

    metric_reader = PeriodicExportingMetricReader(
        OTLPMetricExporter(endpoint=OTLP_ENDPOINT, insecure=True),
        export_interval_millis=3000,
    )
    meter_provider = MeterProvider(resource=resource, metric_readers=[metric_reader])
    metrics.set_meter_provider(meter_provider)

    logger_provider = LoggerProvider(resource=resource)
    logger_provider.add_log_record_processor(
        BatchLogRecordProcessor(OTLPLogExporter(endpoint=OTLP_ENDPOINT, insecure=True))
    )
    set_logger_provider(logger_provider)
    logging.getLogger().addHandler(
        LoggingHandler(level=logging.INFO, logger_provider=logger_provider)
    )

    LoggingInstrumentor().instrument(set_logging_format=False)
    RequestsInstrumentor().instrument()
    return trace.get_tracer(SERVICE_NAME), metrics.get_meter(SERVICE_NAME)


logging.basicConfig(
    level=logging.INFO,
    format=(
        "%(asctime)s %(levelname)s service=%(name)s "
        "trace_id=%(otelTraceID)s span_id=%(otelSpanID)s %(message)s"
    ),
)
tracer, meter = configure_telemetry()
app = Flask(__name__)
FlaskInstrumentor().instrument_app(app)

request_counter = meter.create_counter(
    "http.server.requests",
    description="Number of HTTP requests handled by this service",
)
request_duration = meter.create_histogram(
    "http.server.request.duration",
    unit="ms",
    description="Time spent handling HTTP requests",
)
orders_counter = meter.create_counter(
    "shop.orders",
    description="Number of checkout attempts",
)

logger = logging.getLogger(SERVICE_NAME)


def log_event(message: str, **fields: Any) -> None:
    """Emit a readable log line while keeping structured fields visible."""
    logger.info("%s %s", message, json.dumps(fields, sort_keys=True))


@app.before_request
def start_timer() -> None:
    request.environ["otel.lab.start"] = time.perf_counter()


@app.after_request
def record_request(response):
    started = request.environ.get("otel.lab.start", time.perf_counter())
    duration_ms = (time.perf_counter() - started) * 1000
    route = request.url_rule.rule if request.url_rule else "unmatched"
    attributes = {
        "http.method": request.method,
        "http.route": route,
        "http.status_code": response.status_code,
        "service.name": SERVICE_NAME,
    }
    request_counter.add(1, attributes)
    request_duration.record(duration_ms, attributes)
    # A trace ID in the response makes this exact request easy to find in Jaeger.
    context = trace.get_current_span().get_span_context()
    if context.is_valid:
        response.headers["X-Trace-ID"] = format(context.trace_id, "032x")
    return response


@app.get("/healthz")
def healthz():
    return jsonify({"status": "ok", "service": SERVICE_NAME})


@app.get("/inventory/stock")
def inventory_stock():
    if SERVICE_NAME != "inventory":
        return jsonify(
            {"error": "inventory endpoint belongs to inventory service"}
        ), 404

    sku = request.args.get("sku", "keyboard")
    with tracer.start_as_current_span(
        "inventory.lookup", attributes={"sku": sku}
    ) as span:
        # Bounded, request-scoped fault injection for this local learning lab.
        delay_ms = min(3000, max(0, int(request.args.get("delay_ms", "30"))))
        span.set_attribute("lab.delay_ms", delay_ms)
        time.sleep(delay_ms / 1000)
        if request.args.get("fail") == "1":
            span.set_status(Status(StatusCode.ERROR, "simulated inventory failure"))
            log_event("inventory failed intentionally", sku=sku)
            return jsonify({"error": "simulated inventory failure"}), 500
        if sku == "missing":
            span.set_status(Status(StatusCode.ERROR, "out of stock"))
            span.add_event("inventory.out_of_stock", {"sku": sku})
            log_event("inventory lookup failed", sku=sku)
            return jsonify({"available": False, "sku": sku}), 409

        available = random.randint(3, 25)
        span.set_attribute("inventory.available_units", available)
        log_event("inventory lookup succeeded", sku=sku, available=available)
        return jsonify({"available": True, "sku": sku, "units": available})


@app.get("/checkout")
def checkout():
    if SERVICE_NAME != "shop":
        return jsonify({"error": "checkout endpoint belongs to shop service"}), 404

    item = request.args.get("item", "keyboard")
    should_fail = request.args.get("fail") == "1"
    should_slow = request.args.get("slow") == "1"
    orders_counter.add(1, {"item": item, "service.name": SERVICE_NAME})

    with tracer.start_as_current_span(
        "checkout.prepare",
        attributes={"order.item": item, "order.channel": "lab"},
    ) as span:
        span.add_event("cart.validated", {"item": item})
        if should_slow:
            span.add_event("demo.slow_path", {"sleep_ms": PREPARE_DELAY_MS})
            time.sleep(PREPARE_DELAY_MS / 1000)
        if should_fail:
            span.record_exception(RuntimeError("simulated checkout failure"))
            span.set_status(Status(StatusCode.ERROR, "simulated failure"))
            log_event("checkout failed intentionally", item=item)
            return jsonify({"ok": False, "reason": "simulated failure"}), 500

    try:
        response = requests.get(
            f"{INVENTORY_URL}/inventory/stock",
            params={
                "sku": item,
                "delay_ms": request.args.get("inventory_delay_ms", "30"),
                "fail": request.args.get("inventory_fail", "0"),
            },
            timeout=INVENTORY_TIMEOUT_SECONDS,
        )
    except requests.RequestException as exc:
        current_span = trace.get_current_span()
        current_span.record_exception(exc)
        current_span.set_status(Status(StatusCode.ERROR, "inventory unavailable"))
        log_event("inventory request failed", item=item, error=str(exc))
        return jsonify({"ok": False, "reason": "inventory unavailable"}), 503

    if response.status_code >= 500:
        current_span = trace.get_current_span()
        current_span.set_status(Status(StatusCode.ERROR, "inventory server failure"))
        log_event("inventory server failure", inventory_status=response.status_code)
        return jsonify({"ok": False, "reason": "inventory unavailable"}), 503

    if response.status_code != 200:
        current_span = trace.get_current_span()
        current_span.set_status(Status(StatusCode.ERROR, "item unavailable"))
        log_event("checkout rejected", item=item, inventory_status=response.status_code)
        return jsonify({"ok": False, "reason": "item unavailable"}), 409

    data = response.json()
    log_event("checkout completed", item=item, units=data["units"])
    return jsonify({"ok": True, "item": item, "remaining_units": data["units"]})


@app.errorhandler(Exception)
def handle_unexpected_error(error):
    # Preserve Flask's intentional HTTP errors, such as unknown-route 404s.
    # Catching every exception as 500 would turn client mistakes into outage signals.
    if isinstance(error, HTTPException):
        return jsonify({"ok": False, "reason": error.description}), error.code
    current_span = trace.get_current_span()
    current_span.record_exception(error)
    current_span.set_status(Status(StatusCode.ERROR, "unhandled exception"))
    log_event("unhandled request error", error=str(error))
    return jsonify({"ok": False, "reason": "internal error"}), 500


if __name__ == "__main__":
    log_event("service starting", port=PORT, otlp_endpoint=OTLP_ENDPOINT)
    app.run(host="0.0.0.0", port=PORT)
