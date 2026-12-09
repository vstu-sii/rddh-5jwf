"""Подписанные сессии; tenant и роль берутся только из БД."""

import base64
import hashlib
import hmac
import json
import os
import secrets
import time

from fastapi import Header, HTTPException
from opentelemetry.propagate import inject


def setting(name: str, default: str) -> str:
    value = os.getenv(name, default)
    if os.getenv("APP_ENV") in {"prod", "staging"} and (not value or value == default):
        raise RuntimeError(f"Set {name} explicitly in production")
    return value


def password_hash(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 200_000).hex()
    return f"{salt}:{digest}"


def check_password(password: str, encoded: str) -> bool:
    try:
        salt, _ = encoded.split(":", 1)
        return hmac.compare_digest(password_hash(password, salt), encoded)
    except ValueError:
        return False


def session(user_id: int) -> str:
    payload = base64.urlsafe_b64encode(
        json.dumps({"uid": user_id, "exp": int(time.time()) + 8 * 3600}).encode()
    ).decode()
    signature = hmac.new(
        setting("SESSION_SECRET", "local-session-change-me").encode(), payload.encode(), "sha256"
    ).hexdigest()
    return f"{payload}.{signature}"


def current_user(authorization: str = Header(default="")) -> int:
    try:
        payload, signature = authorization.removeprefix("Bearer ").split(".")
        expected = hmac.new(
            setting("SESSION_SECRET", "local-session-change-me").encode(),
            payload.encode(),
            "sha256",
        ).hexdigest()
        if not hmac.compare_digest(expected, signature):
            raise ValueError
        data = json.loads(base64.urlsafe_b64decode(payload))
        if data["exp"] <= time.time():
            raise ValueError
        return int(data["uid"])
    except (ValueError, KeyError, TypeError):
        raise HTTPException(401, "Войдите в систему") from None


def internal(x_service_token: str = Header(default="")) -> None:
    if not hmac.compare_digest(
        x_service_token, setting("SERVICE_TOKEN", "local-internal-change-me")
    ):
        raise HTTPException(401, "Invalid service token")


def service_headers(user_id: int | None = None) -> dict:
    headers = {"X-Service-Token": setting("SERVICE_TOKEN", "local-internal-change-me")}
    if user_id is not None:
        headers["X-User-ID"] = str(user_id)
    inject(headers)
    return headers
