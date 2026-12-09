"""Дешёвая деградация по model-candidates.md: правила, затем ручной выбор."""

from app.llm_validation import detect_injection
from backend.observability import DEGRADED, event


def fallback(merchant, text, categories, reason):
    category = None
    if not detect_injection(merchant, text):
        hints = {
            "английский": ("english", "английск", "skyeng"),
            "фитнес": ("fitness", "фитнес", "абонемент"),
            "плавание": ("swimming", "плаван", "бассейн"),
        }
        matched = {
            c
            for c in categories
            for label, words in hints.items()
            if label in c.lower() and any(w in f"{merchant} {text}".lower() for w in words)
        }
        if len(matched) == 1:
            category = matched.pop()
    DEGRADED.labels(reason).inc()
    event("llm_adapter", "llm.degraded", reason=reason)
    return {
        "accepted": False,
        "degraded": True,
        "category": category,
        "confidence": None,
        "needs_review": True,
        "reasons": [f"Ручная проверка: {reason}"],
        "llm_provider": "rules",
        "llm_model": "policy-keywords-v1",
        "prompt_version": "delivery-fallback-v1",
        "tokens_in": None,
        "tokens_out": None,
    }
