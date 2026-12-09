"""Require the actual CI run for an exact revision before privileged deployment."""

import json
import os
import re
import sys
import time
import urllib.request


def check(revision):
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError("Invalid revision")
    repository = os.environ["GITHUB_REPOSITORY"]
    headers = {
        "Authorization": "Bearer " + os.environ["GH_TOKEN"],
        "Accept": "application/vnd.github+json",
    }
    for attempt in range(60):
        ready = True
        for workflow in ("ci.yml", "infrastructure.yml"):
            request = urllib.request.Request(
                f"https://api.github.com/repos/{repository}/actions/workflows/{workflow}/runs"
                f"?head_sha={revision}&event=push",
                headers=headers,
            )
            with urllib.request.urlopen(request, timeout=20) as response:
                runs = json.load(response)["workflow_runs"]
            relevant = [r for r in runs if r["head_sha"] == revision and r["head_branch"] == "main"]
            conclusion = relevant[0]["conclusion"] if relevant else None
            if conclusion in {"failure", "cancelled", "timed_out", "action_required"}:
                raise RuntimeError(f"Release gate failed: {workflow}")
            ready = ready and conclusion == "success"
        if ready:
            request = urllib.request.Request(
                f"https://api.github.com/repos/{repository}/branches/main", headers=headers
            )
            with urllib.request.urlopen(request, timeout=20) as response:
                latest = json.load(response)["commit"]["sha"]
            if latest != revision:
                raise RuntimeError("Release superseded by a newer main commit")
            print("Verified CI and Infrastructure for", revision)
            return
        if attempt < 59:
            time.sleep(10)
    raise RuntimeError("Timed out waiting for exact-revision release checks")


if __name__ == "__main__":
    check(sys.argv[1])
