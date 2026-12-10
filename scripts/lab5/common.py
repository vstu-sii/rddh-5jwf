import json
import math
import re
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]


def now():
    return datetime.now(UTC).isoformat()


def percentile(values, fraction):
    """Nearest-rank percentile; no interpolation understating a measured tail."""
    return sorted(values)[max(0, math.ceil(len(values) * fraction) - 1)] if values else None


def save(path, data):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


class Environment:
    def __init__(self, env_file=".env.lab5", project="rddh-lab5"):
        if not re.fullmatch(r"rddh-lab5(?:-[a-z0-9-]+)?", project):
            raise ValueError("Fault/load experiments require an isolated rddh-lab5 project")
        self.project = project
        self.env_file = str(Path(env_file).resolve())
        self.values = dotenv_values(self.env_file)
        if self.values.get("APP_ENV") != "staging":
            raise ValueError("Experiments require APP_ENV=staging")
        self.url = f"http://127.0.0.1:{self.values['APP_PORT']}"
        self.command = [
            "docker",
            "compose",
            "--env-file",
            self.env_file,
            "-p",
            project,
            "-f",
            str(ROOT / "compose.yml"),
            "-f",
            str(ROOT / "compose.monitoring.yml"),
            "-f",
            str(ROOT / "compose.release.yml"),
            "-f",
            str(ROOT / "compose.staging.yml"),
        ]

    def compose(self, *parts, code=None, timeout=300):
        result = subprocess.run(
            [*self.command, *parts],
            input=code,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=True,
        )
        return result.stdout

    def inside(self, code, service="expense_store"):
        result = self.compose("exec", "-T", service, "python", "-", code=code)
        return json.loads(result.splitlines()[-1])

    def internal(self, service, path, payload=None):
        return self.inside(f"""
import json,httpx
from backend.security import service_headers
r=httpx.post('http://{service}:8080'+{path!r},headers=service_headers(),json={payload!r},timeout=20)
print(json.dumps({{'status':r.status_code,'body':r.json()}}))
""")

    def ready(self, timeout=90):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                if httpx.get(self.url + "/health/ready", timeout=6).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(1)
        raise RuntimeError("Isolated system did not recover readiness")

    def internal_ready(self, service, timeout=40):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            reply = self.inside(f"""
import httpx,json
from backend.security import service_headers
try:
    ready=httpx.get('http://{service}:8080/health',headers=service_headers(),timeout=2).status_code==200
except httpx.HTTPError: ready=False
print(json.dumps(ready))
""")
            if reply:
                return
            time.sleep(0.5)
        raise RuntimeError("Internal dependency did not become ready")

    def seed(self, users=16):
        # Separate synthetic company on every invocation. Password never leaves this process/report.
        fixture = self.inside(f"""
import json,os,secrets,uuid,psycopg
from psycopg.rows import dict_row
from backend.security import password_hash
suffix=uuid.uuid4().hex[:12]
hashed=password_hash(secrets.token_hex(16))
with psycopg.connect(os.environ['DATABASE_URL'],row_factory=dict_row) as conn:
    company=conn.execute('INSERT INTO company(name) VALUES (%s) RETURNING id',
        ('Lab5 synthetic '+suffix,)).fetchone()['id']
    category=conn.execute("INSERT INTO expense_category(company_id,code,name,is_reimbursable) "
        "VALUES (%s,'english','English',true) RETURNING id",(company,)).fetchone()['id']
    accounts=[]
    for index in range({users}+1):
        role='accountant' if index=={users} else 'employee'
        user=conn.execute("INSERT INTO app_user(company_id,email,full_name,role,password_hash) "
            "VALUES (%s,%s,'Synthetic Lab5',%s,%s) RETURNING id",
            (company,f'lab5-{{suffix}}-{{index}}@example.test',role,hashed)).fetchone()['id']
        accounts.append({{'id':user}})
print(json.dumps({{'company_id':company,'category_id':category,'employees':accounts[:-1],
    'accountant':accounts[-1]}}))
""")
        return self.inside(
            f"""
import json
from backend.security import session
data={fixture!r}
for user in [*data['employees'],data['accountant']]:
    user['token']=session(user['id'])
print(json.dumps(data))
""",
            service="api",
        )


def arguments(parser):
    parser.add_argument("--env-file", default=".env.lab5")
    parser.add_argument("--project", default="rddh-lab5")
    return parser
