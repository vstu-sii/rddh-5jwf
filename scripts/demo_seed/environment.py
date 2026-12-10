import json
import re
import subprocess
import time
from pathlib import Path

import httpx
from dotenv import dotenv_values

from scripts.lab5.common import ROOT

MARKER = "РДДХ — демонстрация (синтетические данные)"
ACCOUNTS = {
    "anna": {"email": "anna.demo@example.test", "name": "Анна — маркетинг", "role": "employee"},
    "sergey": {
        "email": "sergey.demo@example.test",
        "name": "Сергей — разработка",
        "role": "employee",
    },
    "accountant": {
        "email": "elena.demo@example.test",
        "name": "Елена — бухгалтер",
        "role": "accountant",
    },
}


def execute(command, **kwargs):
    return subprocess.run(
        command,
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        **kwargs,
    ).stdout.strip()


def git(*parts):
    return execute(["git", "-c", f"safe.directory={ROOT.as_posix()}", *parts])


class DemoEnvironment:
    def __init__(self, env_file=".env.demo", project="rddh-demo", state_dir=None):
        if not re.fullmatch(r"rddh-demo(?:-[a-z0-9-]+)?", project):
            raise ValueError("Demo operations require a dedicated rddh-demo* Compose project")
        self.project = project
        self.env_file = Path(env_file).resolve()
        self.values = dotenv_values(self.env_file)
        if self.values.get("APP_ENV") != "staging" or self.values.get("DEMO_ENVIRONMENT") != "1":
            raise ValueError("Refusing demo/reset outside explicitly marked staging environment")
        self.url = f"http://127.0.0.1:{self.values['APP_PORT']}"
        self.state_dir = Path(state_dir or ROOT / ".piptmp" / project).resolve()
        if not self.state_dir.is_relative_to(ROOT / ".piptmp"):
            raise ValueError("Demo state must stay inside workspace/.piptmp")
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.freeze_file = self.state_dir / "freeze.json"

    def command(self):
        root = ROOT
        if self.freeze_file.exists():
            root = Path(json.loads(self.freeze_file.read_text(encoding="utf-8"))["bundle"])
            if not root.is_relative_to(self.state_dir):
                raise ValueError("Invalid frozen bundle location")
        return [
            "docker",
            "compose",
            "--env-file",
            str(self.env_file),
            "-p",
            self.project,
            "-f",
            str(root / "compose.yml"),
            "-f",
            str(root / "compose.monitoring.yml"),
            "-f",
            str(root / "compose.release.yml"),
            "-f",
            str(root / "compose.staging.yml"),
        ]

    def compose(self, *parts, code=None, timeout=300):
        return execute([*self.command(), *parts], input=code, timeout=timeout)

    def inside(self, code, service="expense_store"):
        return json.loads(
            self.compose("exec", "-T", service, "python", "-", code=code).splitlines()[-1]
        )

    def ready(self, timeout=90):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                if httpx.get(self.url + "/health/ready", timeout=5).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        raise RuntimeError("Demo dependencies are not ready")

    def login(self, who):
        key = "DEMO_ACCOUNTANT_PASSWORD" if who == "accountant" else "DEMO_EMPLOYEE_PASSWORD"
        with httpx.Client(base_url=self.url, timeout=15) as client:
            response = client.post(
                "/api/login", json={"email": ACCOUNTS[who]["email"], "password": self.values[key]}
            )
            response.raise_for_status()
            return response.json()
