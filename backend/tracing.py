"""OpenTelemetry SDK → OTLP → Jaeger. Все попытки LLM — отдельные spans."""

from backend.observability import tracer


def setup():
    return tracer()
