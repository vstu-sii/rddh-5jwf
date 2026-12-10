import argparse
import json
import secrets
from pathlib import Path

from scripts.demo_seed.data import reset
from scripts.demo_seed.environment import DemoEnvironment, execute, git
from scripts.demo_seed.freeze import check, freeze
from scripts.init_environment import create
from scripts.lab5.common import ROOT, now, save
from scripts.release_manifest import fingerprint


def configure(path, values):
    lines = path.read_text(encoding="utf-8").splitlines()
    lines = [line for line in lines if line.split("=", 1)[0] not in values]
    lines.extend(f"{key}={value}" for key, value in values.items())
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Isolated Demo Day: start/reset/freeze without touching other tenants"
    )
    parser.add_argument("action", choices=["init", "start", "reset", "status", "freeze"])
    parser.add_argument("--env-file", default=".env.demo")
    parser.add_argument("--project", default="rddh-demo")
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--tag", default="v1.0.2-demo.2")
    args = parser.parse_args(argv)
    if args.action == "init":
        target = Path(args.env_file)
        if not target.name.startswith(".env.demo"):
            raise ValueError("Use an ignored .env.demo* secret file")
        create("staging", target, 400)
        configure(
            target,
            {
                "DEMO_ENVIRONMENT": "1",
                "DEMO_EMPLOYEE_PASSWORD": secrets.token_hex(18),
                "DEMO_ACCOUNTANT_PASSWORD": secrets.token_hex(18),
            },
        )
        return
    env = DemoEnvironment(args.env_file, args.project)
    if args.action == "start":
        if env.freeze_file.exists():
            if args.build:
                raise RuntimeError("Demo is frozen: rebuild/deploy is blocked; reset data instead")
            check(env)
        elif args.build:
            revision = git("rev-parse", "HEAD")
            version = f"demo-{revision[:12]}"
            images = {
                "APP_IMAGE": f"rddh-demo-app:{version}",
                "OCR_IMAGE": f"rddh-demo-ocr:{version}",
                "RELEASE_ID": version,
            }
            for target, key in (("app", "APP_IMAGE"), ("ocr", "OCR_IMAGE")):
                execute(
                    [
                        "docker",
                        "build",
                        "--target",
                        target,
                        "-t",
                        images[key],
                        "--label",
                        f"org.opencontainers.image.revision={revision}",
                        "--label",
                        f"rddh.source.sha256={fingerprint()}",
                        str(ROOT),
                    ],
                    timeout=900,
                )
            configure(env.env_file, images)
            env = DemoEnvironment(args.env_file, args.project)
        else:
            raise RuntimeError("First start requires --build; frozen starts reuse exact images")
        env.compose(
            "up",
            "-d",
            "--no-build",
            "--pull",
            "never" if env.freeze_file.exists() else "missing",
            "--wait",
            "--wait-timeout",
            "300",
            timeout=400,
        )
        print(
            json.dumps({"url": env.url, "project": env.project, "frozen": env.freeze_file.exists()})
        )
    elif args.action == "reset":
        result = reset(env)
        print(
            json.dumps(
                {
                    "expenses": len(result["cases"]),
                    "company_id": result["company_id"],
                    "other_tenant_expenses_preserved": result["other_tenant_expenses_preserved"],
                }
            )
        )
    elif args.action == "freeze":
        record = freeze(env, args.tag)
        if not record.get("config_bundle_activated"):
            env.compose("up", "-d", "--no-build", "--pull", "never", "--wait", timeout=400)
            record.update(config_bundle_activated=True, frozen_at=now())
            save(env.freeze_file, record)
        print(json.dumps({k: record[k] for k in ("tag", "commit", "frozen_at")}))
    else:
        env.ready()
        record = check(env) if env.freeze_file.exists() else None
        print(
            json.dumps(
                {
                    "url": env.url,
                    "project": env.project,
                    "ready": True,
                    "tag": record["tag"] if record else None,
                }
            )
        )
