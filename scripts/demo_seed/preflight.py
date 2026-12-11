"""Read-only operator checks: version, accounts, data, model mode, monitoring and video."""

import argparse
import hashlib
import json
import time
from pathlib import Path

import httpx

from scripts.demo_seed.environment import ACCOUNTS, DemoEnvironment
from scripts.demo_seed.freeze import check
from scripts.lab5.common import now, save


def run(args):
    env = DemoEnvironment(args.env_file, args.project)
    env.ready()
    version = httpx.get(env.url + "/version").json()
    assert version["release"] == env.values["RELEASE_ID"]
    accounts = {}
    for who in ACCOUNTS:
        account = env.login(who)
        with httpx.Client(
            base_url=env.url, headers={"Authorization": "Bearer " + account["token"]}
        ) as client:
            response = client.get("/api/expenses")
            response.raise_for_status()
            accounts[who] = {
                "role": account["user"]["role"],
                "expenses_visible": len(response.json()),
            }
    frozen = check(env) if env.freeze_file.exists() else None
    with httpx.Client(
        base_url=f"http://localhost:{env.values['PROMETHEUS_PORT']}", timeout=10
    ) as client:

        def query(expression):
            r = client.get("/api/v1/query", params={"query": expression})
            r.raise_for_status()
            return r.json()["data"]["result"]

        # Reset briefly stops worker; its last scrape can stay down until the next interval.
        deadline = time.monotonic() + 35
        while True:
            exporters = query('up{job="rddh"}')
            if len(exporters) == 6 and all(float(x["value"][1]) == 1 for x in exporters):
                break
            assert time.monotonic() < deadline, "Application exporters did not recover after reset"
            time.sleep(1)
        alerts = sorted({x["metric"]["alertname"] for x in query('ALERTS{alertstate="firing"}')})
    data = json.loads((env.state_dir / "data.json").read_text(encoding="utf-8"))
    result = {
        "checked_at": now(),
        "url": env.url,
        "environment": "local instructor-approved demo",
        "version": version,
        "tag": frozen["tag"] if frozen else None,
        "freeze_checked": bool(frozen),
        "accounts": accounts,
        "seeded_cases": len(data["cases"]),
        "exporters_up": len(exporters),
        "firing_alerts": alerts,
        "public_url_waived_for_lab6": True,
    }
    if args.backup:
        proof = json.loads((Path(args.backup) / "backup-check.json").read_text(encoding="utf-8"))
        assert proof["offline"] and proof["playback_verified"]
        media = Path(args.backup) / "demo-backup.webm"
        assert hashlib.sha256(media.read_bytes()).hexdigest() == proof["sha256"]
        assert proof["first_decoded_frame_seconds"] <= 3
        assert proof["duration_in_2_to_5_minutes"]
        result["backup"] = proof
    if args.require_freeze:
        assert frozen, "Freeze the checked-out demo release before the final preflight"
    assert not alerts, f"Resolve active alerts before showing the demo: {alerts}"
    save(args.report, result)
    print(json.dumps(result))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", default=".env.demo")
    parser.add_argument("--project", default="rddh-demo")
    parser.add_argument("--backup")
    parser.add_argument("--require-freeze", action="store_true")
    parser.add_argument("--report", default="reports/lab6/preflight.json")
    run(parser.parse_args())
