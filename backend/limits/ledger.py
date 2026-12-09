import os
import uuid
from datetime import UTC, datetime

from fastapi import HTTPException

from backend.observability import DENIALS, event


def policy():
    rules = {
        "request_limit": int(os.getenv("DAILY_REQUEST_LIMIT", "200")),
        "model_request_limit": int(os.getenv("DAILY_LLM_REQUEST_LIMIT", "200")),
        "token_limit": int(os.getenv("DAILY_TOKEN_LIMIT", "100000")),
        "warning_ratio": 0.8,
        "degrade_ratio": 0.9,
    }
    if any(rules[key] <= 0 for key in ("request_limit", "model_request_limit", "token_limit")):
        raise ValueError("Daily limits must be positive integers")
    return rules


def account(conn, user_id):
    day = datetime.now(UTC).date()
    conn.execute(
        "INSERT INTO user_daily_usage(user_id,day) VALUES (%s,%s) ON CONFLICT DO NOTHING",
        (user_id, day),
    )
    return conn.execute(
        "SELECT * FROM user_daily_usage WHERE user_id=%s AND day=%s FOR UPDATE", (user_id, day)
    ).fetchone()


def consume_request(conn, user):
    usage = account(conn, user["id"])
    if usage["requests"] >= policy()["request_limit"]:
        DENIALS.labels("expense_store", "daily_requests").inc()
        event("expense_store", "limit.denied", user_id=user["id"], reason="daily_requests")
        raise HTTPException(429, "Суточный лимит изменений исчерпан. Доступ к чтению сохранён")
    conn.execute(
        "UPDATE user_daily_usage SET requests=requests+1 WHERE user_id=%s AND day=%s",
        (user["id"], usage["day"]),
    )
    return {"remaining": policy()["request_limit"] - usage["requests"] - 1}


def reserve(conn, user, requested):
    usage = account(conn, user["id"])
    rules = policy()
    used = usage["tokens_charged"] + usage["tokens_reserved"]
    if usage["model_requests"] >= rules["model_request_limit"]:
        DENIALS.labels("expense_store", "daily_model_requests").inc()
        event("expense_store", "limit.denied", user_id=user["id"], reason="daily_model_requests")
        return {"allowed": False, "reason": "daily_model_requests", "reservation_id": None}
    ratio = used / rules["token_limit"]
    if used + requested > rules["token_limit"] or ratio >= rules["degrade_ratio"]:
        reason = "daily_tokens" if used + requested > rules["token_limit"] else "budget_degradation"
        DENIALS.labels("expense_store", reason).inc()
        event("expense_store", "limit.denied", user_id=user["id"], reason=reason)
        return {"allowed": False, "reason": reason, "reservation_id": None}
    reservation = uuid.uuid4()
    conn.execute(
        "INSERT INTO llm_token_reservation(id,user_id,day,reserved_tokens) " "VALUES (%s,%s,%s,%s)",
        (reservation, user["id"], usage["day"], requested),
    )
    conn.execute(
        "UPDATE user_daily_usage SET tokens_reserved=tokens_reserved+%s,"
        "model_requests=model_requests+1 "
        "WHERE user_id=%s AND day=%s",
        (requested, user["id"], usage["day"]),
    )
    if (used + requested) / rules["token_limit"] >= rules["warning_ratio"]:
        event("expense_store", "budget.warning", user_id=user["id"], tokens=used + requested)
    return {"allowed": True, "reason": None, "reservation_id": str(reservation)}


def settle(conn, reservation_id, actual):
    # Lock in the same order as reserve: account first, then reservation.
    found = conn.execute(
        "SELECT * FROM llm_token_reservation WHERE id=%s", (reservation_id,)
    ).fetchone()
    if not found:
        raise HTTPException(404, "Reservation not found")
    conn.execute(
        "SELECT 1 FROM user_daily_usage WHERE user_id=%s AND day=%s FOR UPDATE",
        (found["user_id"], found["day"]),
    )
    found = conn.execute(
        "SELECT * FROM llm_token_reservation WHERE id=%s FOR UPDATE", (reservation_id,)
    ).fetchone()
    if found["state"] == "settled":
        return {"status": "already_settled"}
    # Missing usage / transport error may still have incurred inference: charge reservation.
    charged = found["reserved_tokens"] if actual is None else actual
    conn.execute(
        "UPDATE user_daily_usage SET tokens_reserved=tokens_reserved-%s,"
        "tokens_charged=tokens_charged+%s WHERE user_id=%s AND day=%s",
        (found["reserved_tokens"], charged, found["user_id"], found["day"]),
    )
    conn.execute(
        "UPDATE llm_token_reservation SET state='settled',charged_tokens=%s,"
        "settled_at=now() WHERE id=%s",
        (charged, reservation_id),
    )
    if charged > found["reserved_tokens"]:
        DENIALS.labels("expense_store", "provider_usage_overrun").inc()
        event(
            "expense_store",
            "budget.anomaly",
            user_id=found["user_id"],
            tokens=charged,
            reason="provider_usage_overrun",
        )
    return {"status": "settled", "charged_tokens": charged}
