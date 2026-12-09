"""
RDDH AI API — implementation of api/openapi.yaml (OpenAPI 3.1).

The router exposes exactly:
  POST /v1/ai/categorize
  GET  /health/live
  GET  /health/ready

The caller must provide an already-created BaselinePipeline via app.state.ai_pipeline.
JWT verification is delegated to the host application via app.state.authenticator(token)
or a trusted request.state.auth_context populated by authentication middleware.

Install:
    pip install "fastapi>=0.115,<1" "pydantic>=2.7,<3"

Mount:
    from backend.routers.ai import router, install_ai_error_handlers
    app.include_router(router)
    install_ai_error_handlers(app)
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from functools import partial
from typing import Any
from uuid import UUID

from anyio import from_thread
from fastapi import (
    APIRouter,
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Request,
    Response,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from ml.models.baseline import BaselinePipeline, Category, ExpenseInput
from ml.tools.merchant_alias import MerchantAliasTool

LOGGER = logging.getLogger("rddh.ai.router")
router = APIRouter()
bearer_scheme = HTTPBearer(
    auto_error=False,
    scheme_name="bearerAuth",
    bearerFormat="JWT",
    description="Внутренний service-to-service access token.",
)

SCHEMA_VERSION = "categorization-v1"
PROMPT_VERSION = os.getenv("AI_PROMPT_VERSION", "categorize-guardrailed-v1")
MODEL_PROVIDER = "local"
MODEL_NAME = "qwen2.5-7b-instruct"
MODEL_TIMEOUT_SECONDS = float(os.getenv("AI_MODEL_TIMEOUT_SECONDS", "45"))


# ---------------------------------------------------------------------------
# Request contract — mirrors components.schemas in api/openapi.yaml
# ---------------------------------------------------------------------------


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MerchantSource(str, Enum):
    qr = "qr"
    pdf_text = "pdf_text"
    ocr = "ocr"
    user_confirmed = "user_confirmed"


class InputType(str, Enum):
    receipt_photo = "receipt_photo"
    receipt_pdf = "receipt_pdf"


class ExtractionStatus(str, Enum):
    complete = "complete"
    partial = "partial"


class QualityFlag(str, Enum):
    merchant_low_confidence = "merchant_low_confidence"
    items_missing = "items_missing"
    text_truncated = "text_truncated"
    mixed_basket_suspected = "mixed_basket_suspected"
    qr_ocr_conflict = "qr_ocr_conflict"
    document_partially_readable = "document_partially_readable"


class MerchantInput(StrictModel):
    raw: str = Field(min_length=1, max_length=512)
    parsed_candidate: str | None = Field(default=None, max_length=512)
    source: MerchantSource
    extraction_confidence: float | None = Field(default=None, ge=0, le=1)


class ReceiptItem(StrictModel):
    description: str = Field(min_length=1, max_length=512)
    amount_minor: int | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")


class CategorizationContext(StrictModel):
    transaction_description: str | None = Field(default=None, max_length=512)
    input_type: InputType
    extraction_status: ExtractionStatus
    quality_flags: list[QualityFlag] = Field(max_length=20)


class AllowedSubcategory(StrictModel):
    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)


class AllowedCategory(StrictModel):
    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(max_length=512)
    subcategories: list[AllowedSubcategory] = Field(max_length=100)


class CategorizationRequest(StrictModel):
    request_id: UUID
    expense_id: str = Field(min_length=1, max_length=128)
    policy_version: str = Field(min_length=1, max_length=64)
    merchant: MerchantInput
    items: list[ReceiptItem] = Field(max_length=100)
    context: CategorizationContext
    allowed_categories: list[AllowedCategory] = Field(min_length=1, max_length=100)


# ---------------------------------------------------------------------------
# Response contract — mirrors OpenAPI examples and schemas
# ---------------------------------------------------------------------------


class CategorizationResult(StrictModel):
    merchant_canonical: str | None = Field(max_length=512)
    category_id: str | None = Field(max_length=64)
    category: str | None = Field(max_length=128)
    subcategory_id: str | None = Field(max_length=64)
    subcategory: str | None = Field(max_length=128)
    confidence: float = Field(ge=0, le=1)
    needs_review: bool
    reason_code: str = Field(
        pattern=r"^(category_match|merchant_alias_match|low_confidence|insufficient_data|mixed_basket|merchant_unrecognized|ambiguous_transaction)$"
    )
    explanation: str = Field(max_length=500)


class ResponseMeta(StrictModel):
    request_id: UUID
    correlation_id: str = Field(min_length=1, max_length=128)
    schema_version: str = Field(pattern=r"^categorization-v1$")
    prompt_version: str = Field(max_length=64)
    model_provider: str = Field(pattern=r"^local$")
    model_name: str = Field(pattern=r"^qwen2\.5-7b-instruct$")
    latency_ms: int = Field(ge=0)


class CategorizationResponse(StrictModel):
    result: CategorizationResult
    meta: ResponseMeta


class ApiErrorDetail(StrictModel):
    field: str
    issue: str


class ApiError(StrictModel):
    error: str = Field(
        pattern=r"^(bad_request|unauthorized|forbidden|validation_error|rate_limited|internal_error|model_unavailable|model_timeout)$"
    )
    message: str = Field(max_length=500)
    correlation_id: str = Field(max_length=128)
    details: list[ApiErrorDetail] | None = None


class LivenessResponse(StrictModel):
    status: str = Field(pattern=r"^ok$")


class ReadinessResponse(StrictModel):
    status: str = Field(pattern=r"^(ready|not_ready)$")
    model_provider: str = Field(pattern=r"^local$")
    model_name: str = Field(pattern=r"^qwen2\.5-7b-instruct$")
    model_loaded: bool


# ---------------------------------------------------------------------------
# Authentication contract
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AuthContext:
    company_id: str
    scopes: frozenset[str]


def _coerce_auth_context(value: Any) -> AuthContext:
    if isinstance(value, AuthContext):
        context = value
    elif isinstance(value, dict):
        context = AuthContext(
            company_id=str(value.get("company_id") or ""),
            scopes=frozenset(value.get("scopes") or ()),
        )
    else:
        context = AuthContext(
            company_id=str(getattr(value, "company_id", "") or ""),
            scopes=frozenset(getattr(value, "scopes", ()) or ()),
        )

    if not context.company_id:
        raise HTTPException(status_code=401, detail="Invalid auth context.")
    if "ai:categorize" not in context.scopes:
        raise HTTPException(status_code=403, detail="Missing ai:categorize permission.")
    return context


async def get_auth_context(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> AuthContext:
    # A verified context supplied by trusted middleware takes precedence.
    middleware_context = getattr(request.state, "auth_context", None)
    if middleware_context is not None:
        return _coerce_auth_context(middleware_context)

    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=401, detail="Bearer token is required.")

    authenticator = getattr(request.app.state, "authenticator", None)
    if authenticator is None:
        # Fail closed. This module intentionally does not implement JWT crypto
        # or accept an unverified company_id from the request.
        raise HTTPException(status_code=401, detail="Token verifier is not configured.")

    try:
        resolved = authenticator(credentials.credentials)
        if inspect.isawaitable(resolved):
            resolved = await resolved
    except Exception:
        resolved = None

    if resolved is None:
        raise HTTPException(status_code=401, detail="Invalid bearer token.")
    return _coerce_auth_context(resolved)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _get_correlation_id(value: str | None) -> str:
    if value is None:
        return f"corr_{uuid.uuid4().hex}"
    if not value or len(value) > 128:
        raise HTTPException(status_code=400, detail="Invalid X-Correlation-ID.")
    return value


def _error_body(
    code: str,
    message: str,
    correlation_id: str,
    details: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    payload = ApiError(
        error=code,
        message=message[:500],
        correlation_id=correlation_id[:128],
        details=[ApiErrorDetail(**item) for item in details] if details else None,
    )
    return payload.model_dump(exclude_none=True)


def _map_reason_code(value: str, needs_review: bool) -> str:
    mapping = {
        "category_match": "category_match",
        "merchant_alias_match": "merchant_alias_match",
        "low_confidence": "low_confidence",
        "insufficient_data": "insufficient_data",
        "mixed_basket": "mixed_basket",
        "ambiguous_merchant": "merchant_unrecognized",
        "merchant_unrecognized": "merchant_unrecognized",
        "ambiguous_transaction": "ambiguous_transaction",
    }
    if value in mapping:
        return mapping[value]
    return "insufficient_data" if needs_review else "category_match"


def _to_pipeline_input(
    body: CategorizationRequest,
    auth: AuthContext,
) -> tuple[ExpenseInput, list[Category]]:
    # Only the minimal text fields are forwarded. Amount/currency are not needed
    # for categorization and are intentionally not passed to the model.
    merchant_text = body.merchant.raw
    if body.merchant.parsed_candidate:
        merchant_text = f"{body.merchant.raw}; parsed_candidate={body.merchant.parsed_candidate}"

    flags = [flag.value for flag in body.context.quality_flags]
    flags.append(f"merchant_source:{body.merchant.source.value}")
    if body.merchant.extraction_confidence is not None:
        flags.append(f"merchant_extraction_confidence:{body.merchant.extraction_confidence:.3f}")

    descriptions = [item.description for item in body.items]
    if body.context.transaction_description:
        descriptions.append(body.context.transaction_description)

    expense = ExpenseInput(
        expense_id=body.expense_id,
        company_id=auth.company_id,  # tenant is derived only from trusted auth context
        input_type=body.context.input_type.value,
        merchant_raw=merchant_text,
        item_descriptions=tuple(descriptions),
        extraction_status=body.context.extraction_status.value,
        extraction_flags=tuple(flags),
        policy_version=body.policy_version,
        is_mixed_basket=(QualityFlag.mixed_basket_suspected in body.context.quality_flags),
        has_receipt=True,
    )

    # Include allowed subcategory labels as context, then validate the returned
    # subcategory against the exact selected category below.
    categories = [
        Category(
            name=category.name,
            description=(
                category.description
                + (
                    " Подкатегории: " + ", ".join(sub.name for sub in category.subcategories)
                    if category.subcategories
                    else ""
                )
            )[:512],
        )
        for category in body.allowed_categories
    ]
    return expense, categories


def _build_response(
    body: CategorizationRequest,
    pipeline_result: Any,
    correlation_id: str,
    latency_ms: int,
) -> CategorizationResponse:
    needs_review = bool(pipeline_result.needs_review)
    selected_category = None
    selected_subcategory = None

    if not needs_review and pipeline_result.category:
        selected_category = next(
            (c for c in body.allowed_categories if c.name == pipeline_result.category),
            None,
        )
        if selected_category is None:
            needs_review = True

    if selected_category is not None and not needs_review and pipeline_result.subcategory:
        selected_subcategory = next(
            (
                item
                for item in selected_category.subcategories
                if item.name == pipeline_result.subcategory
            ),
            None,
        )
        if selected_subcategory is None:
            needs_review = True

    # The contract requires all category fields to be null when review is needed.
    if needs_review:
        category_id = category_name = subcategory_id = subcategory_name = None
    else:
        category_id = selected_category.id if selected_category else None
        category_name = selected_category.name if selected_category else None
        subcategory_id = selected_subcategory.id if selected_subcategory else None
        subcategory_name = selected_subcategory.name if selected_subcategory else None

    if not needs_review and selected_category is None:
        needs_review = True
        category_id = category_name = subcategory_id = subcategory_name = None

    reason = _map_reason_code(
        str(pipeline_result.reason_code),
        needs_review,
    )
    explanation = str(pipeline_result.explanation or "")[:500]
    if needs_review and not explanation:
        explanation = "Недостаточно данных для безопасного предложения категории."

    return CategorizationResponse(
        result=CategorizationResult(
            merchant_canonical=pipeline_result.merchant_canonical,
            category_id=category_id,
            category=category_name,
            subcategory_id=subcategory_id,
            subcategory=subcategory_name,
            confidence=max(0.0, min(1.0, float(pipeline_result.confidence))),
            needs_review=needs_review,
            reason_code=reason,
            explanation=explanation,
        ),
        meta=ResponseMeta(
            request_id=body.request_id,
            correlation_id=correlation_id,
            schema_version=SCHEMA_VERSION,
            prompt_version=str(pipeline_result.prompt_version or PROMPT_VERSION)[:64],
            model_provider=MODEL_PROVIDER,
            model_name=MODEL_NAME,
            latency_ms=max(0, latency_ms),
        ),
    )


# ---------------------------------------------------------------------------
# Application-level error handlers — install explicitly on the host FastAPI app
# ---------------------------------------------------------------------------


async def request_validation_error_handler(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    corr = request.headers.get("X-Correlation-ID") or f"corr_{uuid.uuid4().hex}"
    details: list[dict[str, str]] = []
    for error in exc.errors():
        location = ".".join(
            str(part) for part in error.get("loc", ()) if part not in ("body", "query")
        )
        details.append(
            {
                "field": location or "body",
                "issue": str(error.get("type", "invalid")),
            }
        )
    return JSONResponse(
        status_code=422,
        content=_error_body(
            "validation_error",
            "Request does not match the OpenAPI contract.",
            corr,
            details,
        ),
    )


async def http_error_handler(request: Request, exc: HTTPException) -> JSONResponse:
    corr = request.headers.get("X-Correlation-ID") or f"corr_{uuid.uuid4().hex}"
    code_by_status = {
        400: "bad_request",
        401: "unauthorized",
        403: "forbidden",
        429: "rate_limited",
        500: "internal_error",
        503: "model_unavailable",
        504: "model_timeout",
    }
    code = code_by_status.get(exc.status_code, "internal_error")
    message = str(exc.detail)
    if isinstance(exc.detail, dict):
        code = exc.detail.get("error", code)
        message = exc.detail.get("message", message)

    headers = dict(exc.headers or {})
    return JSONResponse(
        status_code=exc.status_code,
        content=_error_body(code, message, corr),
        headers=headers,
    )


def install_ai_error_handlers(app: FastAPI) -> None:
    """Register API-contract error handlers on the parent FastAPI application."""
    app.add_exception_handler(RequestValidationError, request_validation_error_handler)
    app.add_exception_handler(HTTPException, http_error_handler)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.post(
    "/v1/ai/categorize",
    operation_id="categorizeExpense",
    tags=["Categorization"],
    response_model=CategorizationResponse,
    responses={
        400: {"model": ApiError},
        401: {"model": ApiError},
        403: {"model": ApiError},
        422: {"model": ApiError},
        429: {"model": ApiError},
        500: {"model": ApiError},
        503: {"model": ApiError},
        504: {"model": ApiError},
    },
)
async def categorize_expense(
    body: CategorizationRequest,
    request: Request,
    response: Response,
    auth: AuthContext = Depends(get_auth_context),
    x_correlation_id: str | None = Header(
        default=None,
        alias="X-Correlation-ID",
        min_length=1,
        max_length=128,
    ),
) -> CategorizationResponse:
    correlation_id = _get_correlation_id(x_correlation_id)
    response.headers["X-Correlation-ID"] = correlation_id

    # Optional host-application rate limiter; it must be tenant-aware.
    rate_limiter = getattr(request.app.state, "ai_rate_limiter", None)
    if rate_limiter is not None:
        allowed = rate_limiter(auth)
        if inspect.isawaitable(allowed):
            allowed = await allowed
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail="AI request rate limit exceeded.",
                headers={"Retry-After": "1"},
            )

    pipeline: BaselinePipeline | None = getattr(request.app.state, "ai_pipeline", None)
    if pipeline is None:
        raise HTTPException(status_code=503, detail="AI pipeline is not configured.")

    expense, categories = _to_pipeline_input(body, auth)
    started = time.perf_counter()

    merchant_alias_tool: MerchantAliasTool | None = getattr(
        request.app.state, "merchant_alias_tool", None
    )
    pipeline_options = {}
    if merchant_alias_tool is not None:

        async def resolve_alias() -> str | None:
            result = await merchant_alias_tool.resolve(
                company_id=auth.company_id,
                policy_version=expense.policy_version,
                scopes=auth.scopes,
                merchant_raw=body.merchant.raw,
            )
            LOGGER.info(
                "merchant_alias_tool correlation_id=%s status=%s", correlation_id, result.status
            )
            return result.merchant_canonical

        pipeline_options["resolve_merchant_alias"] = partial(from_thread.run, resolve_alias)

    try:
        # BaselinePipeline.run is synchronous. Offload it to a worker thread so
        # the ASGI event loop remains responsive.
        result = await asyncio.wait_for(
            run_in_threadpool(
                pipeline.run,
                expense=expense,
                categories=categories,
                use_case="categorize_receipt",
                correlation_id=correlation_id,
                **pipeline_options,
            ),
            timeout=MODEL_TIMEOUT_SECONDS,
        )
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail="Model inference timed out.") from exc
    except Exception as exc:
        # Never expose provider exception messages, prompts, or stack traces.
        if type(exc).__name__ in {"ProviderError", "OutputContractError"}:
            raise HTTPException(
                status_code=503,
                detail="Local model is unavailable or returned an invalid response.",
            ) from exc
        raise HTTPException(status_code=500, detail="Internal AI service error.") from exc

    latency_ms = int((time.perf_counter() - started) * 1000)
    return _build_response(body, result, correlation_id, latency_ms)


@router.get(
    "/health/live",
    operation_id="liveness",
    tags=["Health"],
    response_model=LivenessResponse,
)
async def liveness() -> LivenessResponse:
    # No auth dependency: matches security: [] in OpenAPI.
    return LivenessResponse(status="ok")


@router.get(
    "/health/ready",
    operation_id="readiness",
    tags=["Health"],
    response_model=ReadinessResponse,
)
async def readiness(request: Request, response: Response) -> ReadinessResponse:
    pipeline = getattr(request.app.state, "ai_pipeline", None)
    probe: Callable[[], Any] | None = getattr(request.app.state, "model_readiness", None)

    loaded = False
    if pipeline is not None and probe is not None:
        try:
            probe_result = probe()
            if inspect.isawaitable(probe_result):
                probe_result = await probe_result
            loaded = bool(probe_result)
        except Exception:
            loaded = False
    elif pipeline is not None:
        # A configured Python object is not proof that the local model is loaded.
        loaded = bool(getattr(request.app.state, "model_loaded", False))

    if not loaded:
        response.status_code = 503
        return ReadinessResponse(
            status="not_ready",
            model_provider=MODEL_PROVIDER,
            model_name=MODEL_NAME,
            model_loaded=False,
        )

    return ReadinessResponse(
        status="ready",
        model_provider=MODEL_PROVIDER,
        model_name=MODEL_NAME,
        model_loaded=True,
    )


def create_ai_app(
    *,
    pipeline: BaselinePipeline,
    authenticator: Callable[[str], Any],
    model_readiness: Callable[[], Any],
    merchant_alias_tool: MerchantAliasTool | None = None,
) -> FastAPI:
    """
    Optional standalone app factory. In an existing service, mount router instead.
    authenticator must cryptographically verify JWT and return company_id + scopes.
    """
    app = FastAPI(title="RDDH AI Categorization API", version="1.0.0")
    app.state.ai_pipeline = pipeline
    app.state.authenticator = authenticator
    app.state.model_readiness = model_readiness
    app.state.merchant_alias_tool = merchant_alias_tool
    app.include_router(router)
    install_ai_error_handlers(app)
    return app
