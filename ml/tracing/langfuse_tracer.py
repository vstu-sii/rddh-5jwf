"""Record one generation per provider call, with optional Langfuse export."""

import json
import logging
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import perf_counter
from typing import Any

LOGGER = logging.getLogger("rddh.ai.tracing")


@dataclass
class Generation:
    usage: dict[str, int] = field(default_factory=dict)


class LLMTraceRecorder:
    def __init__(self, *, sink: Callable[[dict[str, Any]], None] | None = None):
        self.sink = sink
        self.langfuse = None
        if os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY"):
            try:
                from langfuse import get_client

                self.langfuse = get_client()
            except Exception as exc:
                LOGGER.warning("langfuse_init_failed error_type=%s", type(exc).__name__)

    @contextmanager
    def generation(
        self,
        *,
        correlation_id: str,
        name: str,
        provider: str,
        model: str,
        metadata: dict[str, Any],
    ) -> Iterator[Generation]:
        attributes = {"correlation_id": correlation_id, "provider": provider, **metadata}
        observation = None
        if self.langfuse is not None:
            try:
                observation = self.langfuse.start_observation(
                    as_type="generation",
                    name=name,
                    model=model,
                    trace_context={"trace_id": self.langfuse.create_trace_id(seed=correlation_id)},
                    metadata=attributes,
                )
            except Exception as exc:
                LOGGER.warning("langfuse_start_failed error_type=%s", type(exc).__name__)

        generation = Generation()
        error_type = None
        http_status = None
        started_at = datetime.now(UTC).isoformat()
        started = perf_counter()
        try:
            yield generation
        except BaseException as exc:
            error_type = type(exc).__name__
            http_status = getattr(exc, "status_code", None)
            raise
        finally:
            event = {
                **attributes,
                "name": name,
                "model": model,
                "started_at_utc": started_at,
                "latency_ms": round((perf_counter() - started) * 1000, 3),
                "status": "error" if error_type else "ok",
                "error_type": error_type,
                "http_status": http_status,
                "input_tokens": generation.usage.get("input_tokens"),
                "output_tokens": generation.usage.get("output_tokens"),
            }
            LOGGER.info("llm_generation %s", json.dumps(event, ensure_ascii=False))
            if self.sink is not None:
                try:
                    self.sink(event)
                except Exception as exc:
                    LOGGER.warning("trace_sink_failed error_type=%s", type(exc).__name__)
            if observation is not None:
                try:
                    try:
                        observation.update(
                            level="ERROR" if error_type else "DEFAULT",
                            status_message=error_type,
                            usage_details=generation.usage or None,
                            metadata=event,
                        )
                    finally:
                        observation.end()
                except Exception as exc:
                    LOGGER.warning("langfuse_end_failed error_type=%s", type(exc).__name__)

    def flush(self) -> None:
        if self.langfuse is not None:
            self.langfuse.flush()
