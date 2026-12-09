"""Exercise actual Compose deployment, two releases, rollback and failed-candidate recovery."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

import httpx
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]


def main(args):
    state = Path(args.state_dir).resolve()
    values = dotenv_values(args.env_file)
    for image in ("rddh-app", "rddh-ocr"):
        for release in ("lab4-a", "lab4-b"):
            subprocess.run(["docker", "tag", f"{image}:dev", f"{image}:{release}"], check=True)
    base = [
        sys.executable,
        str(ROOT / "scripts/deploy.py"),
        "--environment",
        "staging",
        "--state-dir",
        str(state),
        "--wait-timeout",
        "45",
    ]

    def deploy(release, app_image=None):
        return subprocess.run(
            [
                base[0],
                base[1],
                "deploy",
                *base[2:],
                "--env-file",
                args.env_file,
                "--release",
                release,
                "--app-image",
                app_image or f"rddh-app:{release}",
                "--ocr-image",
                f"rddh-ocr:{'lab4-a' if release == 'lab4-bad' else release}",
            ],
            check=False,
            capture_output=True,
            text=True,
            errors="replace",
        )

    assert deploy("lab4-a").returncode == 0
    with httpx.Client(base_url=f"http://localhost:{values['APP_PORT']}", timeout=20) as client:
        logged = client.post(
            "/api/login",
            json={"email": "employee@example.test", "password": values["EMPLOYEE_PASSWORD"]},
        )
        logged.raise_for_status()
        headers = {"Authorization": "Bearer " + logged.json()["token"]}
        seed = client.post(
            "/api/expenses/no-receipt",
            headers=headers,
            json={
                "amount_kopecks": 1,
                "purchased_at": "2026-12-09",
                "employee_comment": "Synthetic rollback preservation check",
            },
        )
        seed.raise_for_status()
        before = client.get("/api/expenses", headers=headers).json()
        assert deploy("lab4-b").returncode == 0
        assert client.get("/version").json()["release"] == "lab4-b"
        subprocess.run([base[0], base[1], "rollback", *base[2:]], check=True, capture_output=True)
        assert client.get("/version").json()["release"] == "lab4-a"
        assert deploy("lab4-bad", "rddh-app:nonexistent-lab4-candidate").returncode != 0
        assert client.get("/version").json()["release"] == "lab4-a"
        after = client.get("/api/expenses", headers=headers).json()
        assert {r["id"] for r in before} <= {r["id"] for r in after}
    result = {
        "environment": "staging",
        "releases_deployed": ["lab4-a", "lab4-b"],
        "rollback_to": "lab4-a",
        "failed_candidate_restored": True,
        "expense_rows_preserved": len(before),
        "note": "Two tags of one verified image exercise orchestration; no remote host used",
    }
    output = Path(args.report)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", default=".env.staging")
    parser.add_argument("--state-dir", default=".piptmp/lab4-deployment-state")
    parser.add_argument("--report", default="reports/lab4/deployment-rehearsal.json")
    main(parser.parse_args())
