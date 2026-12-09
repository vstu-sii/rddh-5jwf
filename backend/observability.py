"""Метрики, безопасные JSON-логи и OTLP в одном процессе сервиса."""

import json
import logging
import os
import time
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from opentelemetry import propagate, trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from prometheus_client import Counter, Gauge, Histogram, start_http_server

HTTP_REQUESTS = Counter(
    "rddh_http_requests", "HTTP responses", ["service", "method", "route", "status"]
)
HTTP_SECONDS = Histogram("rddh_http_duration_seconds", "HTTP latency", ["service", "route"])
DENIALS = Counter("rddh_guard_denials", "Application-enforced denials", ["service", "reason"])
DEGRADED = Counter("rddh_llm_degraded", "Explicit model degradation", ["reason"])
LLM_CALLS = Counter("rddh_llm_calls", "Actual inference attempts", ["outcome"])
LLM_TOKENS = Counter("rddh_llm_tokens", "Provider-reported tokens", ["direction"])
BUDGET_RATIO = Gauge("rddh_budget_utilization_ratio", "Maximum daily user budget ratio", ["kind"])
RESERVED = Gauge("rddh_tokens_reserved", "Outstanding conservative token reservations")
WORKER_TICK = Gauge(
    "rddh_worker_last_success_timestamp_seconds", "Last successful worker loop", ["service"]
)
_provider = None
_metrics_server = None
_configured = set()
SAFE_FIELDS = {
    "service",
    "event",
    "reason",
    "operation",
    "status_code",
    "trace_id",
    "user_id",
    "company_id",
    "expense_id",
    "tokens",
    "release",
    "alertname",
    "state",
    "severity",
}


class JsonFormatter(logging.Formatter):
    def format(self, record):
        data = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "service": os.getenv("SERVICE_NAME", "app"),
            "event": getattr(record, "event", "service.log"),
            "message": record.getMessage()[:500],
        }
        data.update({key: getattr(record, key) for key in SAFE_FIELDS if hasattr(record, key)})
        if record.exc_info:
            # Payloads/headers in exception strings and stack locals are not logged.
            data["exception_type"] = record.exc_info[0].__name__
        return json.dumps(data, ensure_ascii=False)


def tracer():
    global _provider
    if _provider is None:
        _provider = TracerProvider(
            resource=Resource.create(
                {
                    "service.name": os.getenv("SERVICE_NAME", "rddh-app"),
                    "service.version": os.getenv("RELEASE_ID", "development"),
                    "deployment.environment": os.getenv("APP_ENV", "dev"),
                }
            )
        )
        if os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
            _provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        trace.set_tracer_provider(_provider)
    return trace.get_tracer("rddh.infrastructure")


def configure(service):
    global _metrics_server
    if service in _configured:
        return
    _configured.add(service)
    formatter = JsonFormatter()
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    stream = logging.StreamHandler()
    stream.setFormatter(formatter)
    root.handlers = [stream]
    if os.getenv("LOG_DIR"):
        directory = Path(os.environ["LOG_DIR"])
        directory.mkdir(parents=True, exist_ok=True)
        file = RotatingFileHandler(
            directory / f"{service}.log", maxBytes=5_000_000, backupCount=2, encoding="utf-8"
        )
        file.setFormatter(formatter)
        root.addHandler(file)
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).handlers = []
        logging.getLogger(name).propagate = True
    # Our middleware records route templates; raw access logs could expose query-string secrets.
    logging.getLogger("uvicorn.access").disabled = True
    if os.getenv("METRICS_PORT") and _metrics_server is None:
        _metrics_server = start_http_server(int(os.environ["METRICS_PORT"]))
    tracer()


def event(service, name, **fields):
    context = trace.get_current_span().get_span_context()
    data = {key: value for key, value in fields.items() if key in SAFE_FIELDS}
    data.update(service=service, event=name)
    if context.is_valid:
        data["trace_id"] = format(context.trace_id, "032x")
    logging.getLogger("rddh").info(name, extra=data)


def instrument(app, service):
    configure(service)

    @app.middleware("http")
    async def observe(request, call_next):
        started = time.monotonic()
        status = 500
        with tracer().start_as_current_span(
            f"{request.method} request",
            context=propagate.extract(request.headers),
            kind=trace.SpanKind.SERVER,
        ) as span:
            try:
                response = await call_next(request)
                status = response.status_code
                response.headers["X-Trace-ID"] = format(span.get_span_context().trace_id, "032x")
                return response
            finally:
                route = getattr(request.scope.get("route"), "path", "unmatched")
                HTTP_REQUESTS.labels(service, request.method, route, str(status)).inc()
                HTTP_SECONDS.labels(service, route).observe(time.monotonic() - started)
                span.update_name(f"{request.method} {route}")
                span.set_attribute("http.route", route)
                span.set_attribute("http.response.status_code", status)
                if status in (401, 403):
                    DENIALS.labels(service, "authorization").inc()
                event(
                    service,
                    "http.request",
                    operation=f"{request.method} {route}",
                    status_code=status,
                )
