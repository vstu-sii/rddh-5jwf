"""Bounded in-process cache of validated categorization answers."""

from collections import OrderedDict
from threading import Lock
from time import monotonic
from typing import Any


class AnswerCache:
    def __init__(self, *, capacity: int = 128, ttl_s: float = 300.0):
        if capacity < 1 or ttl_s <= 0:
            raise ValueError("Cache capacity and TTL must be positive.")
        self.capacity = capacity
        self.ttl_s = ttl_s
        self._entries: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()
        self._lock = Lock()

    def get(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            expires, answer = entry
            if expires <= monotonic():
                del self._entries[key]
                return None
            self._entries.move_to_end(key)
            return answer.copy()

    def put(self, key: str, answer: dict[str, Any]) -> None:
        with self._lock:
            self._entries[key] = (monotonic() + self.ttl_s, answer.copy())
            self._entries.move_to_end(key)
            if len(self._entries) > self.capacity:
                self._entries.popitem(last=False)
