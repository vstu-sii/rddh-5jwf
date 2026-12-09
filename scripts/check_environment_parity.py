"""Check staging/prod Compose service parity without printing resolved secrets."""

import argparse
import json
import subprocess
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]


def render(env_file, environment):
    result = subprocess.run(
        [
            "docker",
            "compose",
            "--env-file",
            env_file,
            "-p",
            f"rddh-{environment}",
            "-f",
            str(ROOT / "compose.yml"),
            "-f",
            str(ROOT / "compose.monitoring.yml"),
            "-f",
            str(ROOT / f"compose.{environment}.yml"),
            "config",
            "--format",
            "json",
        ],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    services = json.loads(result.stdout)["services"]
    for service in services.values():
        service.get("environment", {}).pop("APP_ENV", None)
        for port in service.get("ports", []):
            port.pop("published", None)
    return services


def main(args):
    # One env deliberately removes secret/port differences from the comparison.
    assert dotenv_values(args.env_file).get("GRAFANA_PASSWORD"), "Initialize the env file first"
    staging = render(args.env_file, "staging")
    production = render(args.env_file, "production")
    assert staging == production, "Service topology differs beyond APP_ENV and published ports"
    report = {
        "service_count": len(staging),
        "services": sorted(staging),
        "same_images_dependencies_volumes_networks_commands_healthchecks": True,
        "allowed_differences": ["APP_ENV", "published ports", "project-scoped data and secrets"],
        "note": "Resolved configuration comparison; actual running environment tested separately",
    }
    output = Path(args.report)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", default=".env.staging")
    parser.add_argument("--report", default="reports/lab4/environment-parity.json")
    main(parser.parse_args())
