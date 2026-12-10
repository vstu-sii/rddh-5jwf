"""Deploy/rollback immutable app and OCR images with the same Compose topology.

No secrets are copied into release state. Never removes database or receipt volumes.
"""

import argparse
import json
import os
import re
import subprocess
import urllib.request
from contextlib import contextmanager
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def deployment_lock(directory):
    directory.mkdir(parents=True, exist_ok=True)
    lock = directory / "deployment.lock"
    descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        os.write(descriptor, str(os.getpid()).encode())
        yield
    finally:
        os.close(descriptor)
        lock.unlink()


def compose_command(manifest):
    root = Path(manifest["root"])
    command = [
        "docker",
        "compose",
        "--env-file",
        manifest["env_file"],
        "-p",
        manifest["project"],
        "-f",
        str(root / "compose.yml"),
        "-f",
        str(root / "compose.monitoring.yml"),
    ]
    # Previous releases may predate the digest overlay; preserve their original recipe on rollback.
    if (root / "compose.release.yml").exists():
        command.extend(["-f", str(root / "compose.release.yml")])
    command.extend(["-f", str(root / f"compose.{manifest['environment']}.yml")])
    return command


def apply(manifest, wait_timeout):
    values = {
        key: value
        for key, value in dotenv_values(manifest["env_file"]).items()
        if value is not None
    }
    for key in (
        "SERVICE_TOKEN",
        "SESSION_SECRET",
        "EMPLOYEE_PASSWORD",
        "ACCOUNTANT_PASSWORD",
        "POSTGRES_PASSWORD",
        "GRAFANA_PASSWORD",
    ):
        if not values.get(key) or values[key] in {
            "demo-password",
            "rddh",
            "your_grafana_password",
            "local-session-change-me",
            "local-internal-change-me",
        }:
            raise ValueError(f"Set a non-demo secret: {key}")
    env = {
        **os.environ,
        **values,
        "APP_IMAGE": manifest["app_image"],
        "OCR_IMAGE": manifest["ocr_image"],
        "RELEASE_ID": manifest["release"],
    }
    command = compose_command(manifest)
    subprocess.run([*command, "config", "-q"], env=env, check=True)
    subprocess.run(
        [
            *command,
            "up",
            "-d",
            "--no-build",
            "--pull",
            "never",
            "--wait",
            "--wait-timeout",
            str(wait_timeout),
        ],
        env=env,
        check=True,
    )
    with urllib.request.urlopen(
        f"http://127.0.0.1:{values['APP_PORT']}/version", timeout=10
    ) as response:
        actual = json.load(response)
    if actual["release"] != manifest["release"]:
        raise RuntimeError("Deployed version does not match the selected release")


def run(args):
    directory = Path(args.state_dir).resolve()
    state_path = directory / f"{args.environment}.json"
    with deployment_lock(directory):
        state = json.loads(state_path.read_text()) if state_path.exists() else {"history": []}
        history = state["history"]
        if args.action == "rollback":
            if len(history) < 2:
                raise ValueError("No previous successful release")
            target = history[-2]
            apply(target, args.wait_timeout)
            next_state = {"history": history[:-1], "rolled_back": history[-1]["release"]}
        else:
            if not all((args.release, args.app_image, args.ocr_image, args.env_file)):
                raise ValueError("Deploy requires release, app-image, ocr-image and env-file")
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", args.release):
                raise ValueError("Invalid release identifier")
            for image in (args.app_image, args.ocr_image):
                if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/@:-]+", image):
                    raise ValueError("Invalid image reference")
            target = {
                "root": str(ROOT),
                "env_file": str(Path(args.env_file).resolve()),
                "project": args.project or f"rddh-{args.environment}",
                "environment": args.environment,
                "release": args.release,
                "app_image": args.app_image,
                "ocr_image": args.ocr_image,
            }
            try:
                apply(target, args.wait_timeout)
            except (subprocess.CalledProcessError, OSError, RuntimeError):
                if history:
                    print("Candidate failed. Restoring previous successful release.", flush=True)
                    apply(history[-1], args.wait_timeout)
                raise
            next_state = {"history": [*history[-9:], target]}
        temporary = state_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(next_state, indent=2), encoding="utf-8")
        temporary.replace(state_path)
        print(
            json.dumps(
                {
                    "action": args.action,
                    "release": target["release"],
                    "environment": args.environment,
                }
            )
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["deploy", "rollback"])
    parser.add_argument("--environment", choices=["staging", "production"], required=True)
    parser.add_argument("--state-dir", required=True)
    parser.add_argument("--env-file")
    parser.add_argument("--project")
    parser.add_argument("--release")
    parser.add_argument("--app-image")
    parser.add_argument("--ocr-image")
    parser.add_argument("--wait-timeout", type=int, default=240)
    run(parser.parse_args())
