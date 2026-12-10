"""Public API: подписанная сессия → store HTTP; SQL/S3 здесь отсутствуют."""

import base64
import csv
import io
import logging
import os
from pathlib import Path

import httpx
import redis
from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from redis.asyncio import Redis as AsyncRedis

from backend.models import Confirmation, Decision, Login, MissingReceipt, RegistryPeriod
from backend.observability import instrument
from backend.security import current_user, service_headers, session

app = FastAPI(title="RDDH — Учёт расходов", version="0.3.0")
instrument(app, "api")
WEB = Path(__file__).resolve().parents[1] / "frontend" / "app"


async def store(method, path, user_id=None, **kwargs):
    async with httpx.AsyncClient(timeout=40) as client:
        try:
            response = await client.request(
                method,
                os.getenv("EXPENSE_STORE_URL", "http://localhost:8080") + path,
                headers=service_headers(user_id),
                **kwargs,
            )
        except httpx.HTTPError:
            raise HTTPException(503, "Хранилище временно недоступно. Повторите запрос") from None
    if response.is_error:
        try:
            message = response.json().get("detail", "Ошибка хранилища")
        except ValueError:
            message = "Ошибка хранилища"
        if response.status_code >= 500:
            # Do not expose dependency errors or retry mutating requests automatically.
            raise HTTPException(
                503,
                "Хранилище временно недоступно. Повторите запрос",
                headers={"Retry-After": "3"},
            )
        raise HTTPException(response.status_code, message)
    return response.json()


# AT-20: ограничитель частоты загрузок (скользящее окно на пользователя).
# При превышении лимита возвращается 429 с Retry-After; при недоступности
# Redis лимитер отключается (fail-open), чтобы не блокировать учёт расходов.
UPLOAD_RATE_LIMIT = int(os.getenv("UPLOAD_RATE_LIMIT", "60"))  # загрузок в минуту
UPLOAD_RATE_WINDOW_SECONDS = 60


async def enforce_upload_rate_limit(user_id: int) -> None:
    queue = AsyncRedis.from_url(
        os.getenv("REDIS_URL", "redis://localhost:6379/0"),
        socket_connect_timeout=2,
        socket_timeout=2,
    )
    key = f"rate_limit:uploads:{user_id}"
    try:
        count = await queue.incr(key)
        if count == 1:
            await queue.expire(key, UPLOAD_RATE_WINDOW_SECONDS)
        if count > UPLOAD_RATE_LIMIT:
            ttl = await queue.ttl(key)
            raise HTTPException(
                429,
                "Слишком много загрузок. Повторите позже.",
                headers={"Retry-After": str(max(ttl, 1))},
            )
    except redis.RedisError:
        logging.getLogger(__name__).warning("Redis unavailable; rate limit disabled")
    finally:
        await queue.aclose()


@app.get("/")
def root():
    return FileResponse(WEB / "index.html")


@app.get("/employee.html")
@app.get("/backoffice.html")
def screen():
    return FileResponse(WEB / "index.html")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/health/ready")
async def ready():
    await store("GET", "/health")
    queue = AsyncRedis.from_url(
        os.getenv("REDIS_URL", "redis://localhost:6379/0"),
        socket_connect_timeout=2,
        socket_timeout=2,
    )
    try:
        if not await queue.ping():
            raise redis.RedisError
    except redis.RedisError:
        raise HTTPException(503, "Очередь недоступна") from None
    finally:
        await queue.aclose()
    return {"status": "ok"}


@app.post("/api/login")
async def login(body: Login):
    user = await store("POST", "/login", json=body.model_dump())
    return {"token": session(user["id"]), "user": user}


@app.get("/api/me")
async def me(uid=Depends(current_user)):
    return await store("GET", "/me", uid)


@app.get("/api/categories")
async def categories(uid=Depends(current_user)):
    return await store("GET", "/categories", uid)


@app.get("/api/expenses")
async def expenses(uid=Depends(current_user)):
    return await store("GET", "/expenses", uid)


@app.post("/api/expenses", status_code=202)
async def upload(file: UploadFile = File(), uid=Depends(current_user)):
    await enforce_upload_rate_limit(uid)
    data = await file.read(5_242_881)
    if len(data) > 5_242_880:
        raise HTTPException(413, "Максимальный размер чека — 5 МБ")
    await store("POST", "/limits/request", uid)
    row = await store(
        "POST", "/expenses", uid, files={"file": ("receipt", data, file.content_type)}
    )
    queue = AsyncRedis.from_url(
        os.getenv("REDIS_URL", "redis://localhost:6379/0"),
        socket_connect_timeout=2,
        socket_timeout=2,
    )
    try:
        await queue.lpush("recognition:wakeup", str(row["id"]))
    except redis.RedisError:
        logging.getLogger(__name__).warning("Redis unavailable; worker will poll durable outbox")
    finally:
        await queue.aclose()
    return row


@app.post("/api/expenses/no-receipt", status_code=201)
async def no_receipt(body: MissingReceipt, uid=Depends(current_user)):
    await store("POST", "/limits/request", uid)
    return await store("POST", "/expenses/no-receipt", uid, json=body.model_dump(mode="json"))


@app.get("/api/expenses/{expense_id}")
async def detail(expense_id: int, uid=Depends(current_user)):
    return await store("GET", f"/expenses/{expense_id}", uid)


@app.get("/api/expenses/{expense_id}/file")
async def receipt(expense_id: int, uid=Depends(current_user)):
    result = await store("GET", f"/expenses/{expense_id}/file", uid)
    return Response(
        base64.b64decode(result["data"]),
        media_type=result["mime_type"],
        headers={"Content-Disposition": "inline; filename=receipt"},
    )


@app.post("/api/expenses/{expense_id}/submit")
async def submit(expense_id: int, body: Confirmation, uid=Depends(current_user)):
    await store("POST", "/limits/request", uid)
    return await store(
        "POST", f"/expenses/{expense_id}/submit", uid, json=body.model_dump(mode="json")
    )


@app.post("/api/expenses/{expense_id}/decision")
async def decision(expense_id: int, body: Decision, uid=Depends(current_user)):
    await store("POST", "/limits/request", uid)
    return await store("POST", f"/expenses/{expense_id}/decision", uid, json=body.model_dump())


@app.post("/api/registries", status_code=201)
async def create_registry(body: RegistryPeriod, uid=Depends(current_user)):
    await store("POST", "/limits/request", uid)
    return await store("POST", "/registries", uid, json=body.model_dump(mode="json"))


@app.get("/api/registries")
async def registries(uid=Depends(current_user)):
    return await store("GET", "/registries", uid)


@app.get("/api/registries/{registry_id}")
async def registry(registry_id: int, uid=Depends(current_user)):
    return await store("GET", f"/registries/{registry_id}", uid)


@app.get("/api/registries/{registry_id}/csv")
async def registry_csv(registry_id: int, uid=Depends(current_user)):
    reg = await store("GET", f"/registries/{registry_id}", uid)
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow(["Расход", "Сотрудник", "Продавец", "Включён", "Сумма (коп.)", "Причина"])
    for item in reg["items"]:
        values = [
            item["expense_id"],
            item["full_name"],
            item["merchant_raw"] or "",
            item["included"],
            item["amount_kopecks"],
            item["exclusion_reason"] or "",
        ]
        writer.writerow(
            [
                "'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else v
                for v in values
            ]
        )
    return Response(
        buffer.getvalue().encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=registry-{registry_id}.csv"},
    )


app.mount("/assets", StaticFiles(directory=WEB), name="assets")


@app.get("/api/budget")
async def budget(uid=Depends(current_user)):
    return await store("GET", "/limits/status", uid)


@app.get("/version")
def version():
    return {
        "release": os.getenv("RELEASE_ID", "development"),
        "environment": os.getenv("APP_ENV", "dev"),
    }
