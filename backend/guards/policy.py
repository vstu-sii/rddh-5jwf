from fastapi import HTTPException

from backend.observability import DENIALS, event


def require_role(user, role, operation):
    if user["role"] != role:
        DENIALS.labels("expense_store", "role").inc()
        event(
            "expense_store", "guard.denied", reason="role", operation=operation, user_id=user["id"]
        )
        raise HTTPException(403, "Недостаточно прав для операции")


def assert_no_payment_fields(payload):
    """LLM may suggest a category; it never writes a status, amount or approval."""
    prohibited = {"status", "amount_kopecks", "purchased_at", "is_reimbursable", "decided_by"}
    if prohibited.intersection(payload):
        DENIALS.labels("llm_adapter", "model_authority").inc()
        event("llm_adapter", "guard.denied", reason="model_authority")
        return False
    return True
