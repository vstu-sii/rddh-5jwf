"""Refuse a changed/missing Ollama model digest; does not download or run inference."""

import argparse
import json
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]


def verify(url, lock):
    response = httpx.get(url.rstrip("/") + "/api/tags", timeout=10)
    response.raise_for_status()
    found = next((m for m in response.json()["models"] if m["name"] == lock["model"]), None)
    actual = found.get("digest", "") if found else ""
    if not isinstance(actual, str) or actual.removeprefix("sha256:") != lock[
        "manifest_digest"
    ].removeprefix("sha256:"):
        raise RuntimeError("Pinned Qwen digest missing or changed; do not accept model metrics")
    return {"model": lock["model"], "digest": lock["manifest_digest"], "verified": True}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://llm_runtime:11434")
    parser.add_argument(
        "--pull", action="store_true", help="Download, then require the locked digest"
    )
    args = parser.parse_args()
    lock = json.loads((ROOT / "locks/model.json").read_text())
    if args.pull:
        response = httpx.post(
            args.url.rstrip("/") + "/api/pull",
            json={"model": lock["model"], "stream": False},
            timeout=1800,
        )
        response.raise_for_status()
    print(json.dumps(verify(args.url, lock)))
