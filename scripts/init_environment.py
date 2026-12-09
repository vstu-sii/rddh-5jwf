"""Создать отдельный env с секретами, не перезаписывая существующий файл."""

import argparse
import secrets
from pathlib import Path


def create(environment, output, offset):
    target = Path(output)
    if target.exists():
        raise FileExistsError(f"Environment file already exists: {target}")
    values = {
        "APP_ENV": environment,
        "APP_PORT": str(8000 + offset),
        "EMPLOYEE_APP_PORT": str(3000 + offset),
        "BACKOFFICE_PORT": str(3001 + offset),
        "TRACING_PORT": str(16686 + offset),
        "GRAFANA_PORT": str(3002 + offset),
        "PROMETHEUS_PORT": str(9090 + offset),
        "ALERTMANAGER_PORT": str(9093 + offset),
        "POSTGRES_USER": "rddh",
        "POSTGRES_DB": "rddh",
        "S3_BUCKET": "receipts",
        "LLM_PROVIDER": "local",
        "LLM_MODEL": "qwen2.5:7b-instruct",
        "LLM_BASE_URL": "http://llm_runtime:11434/v1",
        "LLM_MAX_OUTPUT_TOKENS": "150",
        "DAILY_REQUEST_LIMIT": "200",
        "DAILY_LLM_REQUEST_LIMIT": "200",
        "DAILY_TOKEN_LIMIT": "100000",
        "LLM_TRACE_CAPTURE_CONTENT": "0",
        "GRAFANA_USER": "admin",
    }
    for key in (
        "POSTGRES_PASSWORD",
        "SESSION_SECRET",
        "SERVICE_TOKEN",
        "EMPLOYEE_PASSWORD",
        "ACCOUNTANT_PASSWORD",
        "GRAFANA_PASSWORD",
    ):
        values[key] = secrets.token_hex(24)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8") as file:
        file.write("\n".join(f"{key}={value}" for key, value in values.items()) + "\n")
    print(f"Created {target}. Secret values are stored only in that file.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--environment", choices=["staging", "prod"], required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--port-offset", type=int, default=100)
    args = parser.parse_args()
    create(args.environment, args.output, args.port_offset)
