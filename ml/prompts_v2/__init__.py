"""Lab 4 prompt variants for the categorization baseline."""

from pathlib import Path

from ml.models.baseline import build_messages

VERSION = "categorize-guardrailed-v2"
COMPACT_VERSION = "categorize-guardrailed-v2-compact"
SYSTEM_V2 = Path(__file__).with_name("categorize-v2.txt").read_text(encoding="utf-8").strip()


def build_v2_messages(**kwargs) -> list[dict[str, str]]:
    messages = build_messages(**kwargs)
    messages[0]["content"] = SYSTEM_V2
    return messages


def build_compact_messages(**kwargs) -> list[dict[str, str]]:
    return build_v2_messages(compact=True, **kwargs)
