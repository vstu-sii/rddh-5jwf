"""Live budgets, guardrails, Prometheus → Alertmanager → audit, Loki and Grafana/Jaeger.

Creates a synthetic isolated tenant. No real LLM usage is claimed or simulated as provider tokens.
"""

import argparse
import json
import secrets
import subprocess
import time
import uuid
from pathlib import Path

import httpx
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]


def run(args):
    values = dotenv_values(args.env_file)
    command = [
        "docker",
        "compose",
        "--env-file",
        str(Path(args.env_file).resolve()),
        "-p",
        args.project,
        "-f",
        str(ROOT / "compose.yml"),
        "-f",
        str(ROOT / "compose.monitoring.yml"),
        "-f",
        str(ROOT / "compose.staging.yml"),
    ]

    def inside(code):
        result = subprocess.run(
            [*command, "exec", "-T", "expense_store", "python", "-"],
            input=code,
            text=True,
            capture_output=True,
            check=True,
            encoding="utf-8",
        )
        return json.loads(result.stdout.splitlines()[-1])

    seed = {"suffix": uuid.uuid4().hex[:12], "password": secrets.token_hex(20)}
    fixture = inside(f"""
import os,json,psycopg
from psycopg.rows import dict_row
from backend.security import password_hash
data={seed!r}
with psycopg.connect(os.environ['DATABASE_URL'],row_factory=dict_row) as conn:
    company=conn.execute(
        "INSERT INTO company(name) VALUES (%s) RETURNING id",
        ('Lab4 acceptance '+data['suffix'],)).fetchone()['id']
    users=[]
    for index,role in enumerate(('employee','employee','accountant','employee')):
        email=f"lab4-{{data['suffix']}}-{{index}}@example.test"
        row=conn.execute(
            "INSERT INTO app_user(company_id,email,full_name,role,password_hash) "
            "VALUES (%s,%s,'Synthetic acceptance',%s,%s) RETURNING id",
            (company,email,role,password_hash(data['password']))).fetchone()
        users.append({{'id':row['id'],'email':email}})
    expense=conn.execute(
        "INSERT INTO expense(company_id,employee_id,status,amount_kopecks) "
        "VALUES (%s,%s,'submitted',10000) RETURNING id",
        (company,users[0]['id'])).fetchone()['id']
print(json.dumps({{'company_id':company,'users':users,'expense_id':expense}}))
""")
    user_a, user_b, _, control_user = fixture["users"]

    def internal(path, payload=None, uid=None, method="POST", target="expense_store", status=200):
        reply = inside(f"""
import json,httpx
from backend.security import service_headers
response=httpx.request({method!r},'http://{target}:8080'+{path!r},headers=service_headers({uid!r}),json={payload!r},timeout=20)
print(json.dumps({{'status':response.status_code,'data':response.json()}}))
""")
        assert reply["status"] == status, reply
        return reply["data"]

    def login(client, user):
        response = client.post(
            "/api/login", json={"email": user["email"], "password": seed["password"]}
        )
        response.raise_for_status()
        return {"Authorization": "Bearer " + response.json()["token"]}

    def query(client, expression):
        response = client.get("/api/v1/query", params={"query": expression})
        response.raise_for_status()
        return response.json()["data"]["result"]

    with (
        httpx.Client(base_url=f"http://localhost:{values['APP_PORT']}", timeout=20) as api,
        httpx.Client(base_url=f"http://localhost:{values['PROMETHEUS_PORT']}", timeout=20) as prom,
        httpx.Client(
            base_url=f"http://localhost:{values['GRAFANA_PORT']}",
            auth=(values["GRAFANA_USER"], values["GRAFANA_PASSWORD"]),
            timeout=20,
        ) as grafana,
    ):
        header_a = login(api, user_a)
        header_b = login(api, user_b)
        header_control = login(api, control_user)
        assert (
            api.get(f"/api/expenses/{fixture['expense_id']}", headers=header_b).status_code == 404
        )
        assert (
            api.post(
                f"/api/expenses/{fixture['expense_id']}/decision",
                headers=header_a,
                json={"status": "approved", "reason": "Cannot self approve"},
            ).status_code
            == 403
        )
        internal(
            "/limits/reserve",
            {"company_id": fixture["company_id"] + 100000, "tokens": 10},
            uid=user_a["id"],
            status=403,
        )
        rules = api.get("/api/budget", headers=header_a).json()

        # Exercise concurrent reservations against the remaining daily budget.
        concurrency = inside(f"""
import concurrent.futures,json,httpx
from backend.security import service_headers
uid={user_b['id']}
def attempt(_):
    r=httpx.post('http://expense_store:8080/limits/reserve',headers=service_headers(uid),
        json={{'company_id':{fixture['company_id']},'tokens':{rules['token_limit'] // 2 + 1}}},
        timeout=20)
    r.raise_for_status()
    return r.json()
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    replies=list(pool.map(attempt,range(4)))
allowed=[r for r in replies if r['allowed']]
assert len(allowed)==1,replies
r=httpx.post('http://expense_store:8080/limits/'+allowed[0]['reservation_id']+'/settle',headers=service_headers(uid),json={{'actual_tokens':0}})
r.raise_for_status()
print(json.dumps({{'attempts':4,'allowed':len(allowed)}}))
""")
        # Reserve and settle synthetic usage in the test ledger, not provider-token metrics.
        first = internal(
            "/limits/reserve",
            {"company_id": fixture["company_id"], "tokens": rules["token_limit"] * 8 // 10},
            uid=user_a["id"],
        )
        internal(
            f"/limits/{first['reservation_id']}/settle",
            {"actual_tokens": rules["token_limit"] * 8 // 10},
            uid=user_a["id"],
        )
        again = internal(
            f"/limits/{first['reservation_id']}/settle", {"actual_tokens": 1}, uid=user_a["id"]
        )
        assert again["status"] == "already_settled"
        second = internal(
            "/limits/reserve",
            {"company_id": fixture["company_id"], "tokens": rules["token_limit"] // 10},
            uid=user_a["id"],
        )
        internal(
            f"/limits/{second['reservation_id']}/settle",
            {"actual_tokens": rules["token_limit"] // 10},
            uid=user_a["id"],
        )
        denied = internal(
            "/categorize",
            {
                "expense_id": fixture["expense_id"],
                "user_id": user_a["id"],
                "company_id": fixture["company_id"],
                "merchant_raw": "Skyeng",
                "document_text": "English course",
                "categories": ["Обучение / Английский язык"],
            },
            target="llm_adapter",
        )
        assert denied["degraded"] and denied["needs_review"]
        assert denied["llm_provider"] == "rules"
        assert "budget_degradation" in denied["reasons"][0]
        hard_denial = internal(
            "/limits/reserve",
            {"company_id": fixture["company_id"], "tokens": rules["token_limit"] + 1},
            uid=user_a["id"],
        )
        assert not hard_denial["allowed"] and hard_denial["reason"] == "daily_tokens"
        request_test = inside(f"""
import json,httpx
from backend.security import service_headers
with httpx.Client(headers=service_headers({user_a['id']}),timeout=20) as client:
    for _ in range({rules['request_limit']}):
        r=client.post('http://expense_store:8080/limits/request')
        if r.status_code==429: break
        r.raise_for_status()
print(json.dumps({{'done':True}}))
""")
        assert request_test["done"]
        mutation = api.post(
            "/api/expenses/no-receipt",
            headers=header_a,
            json={
                "amount_kopecks": 10000,
                "purchased_at": "2026-12-09",
                "employee_comment": "Acceptance fixture",
            },
        )
        assert mutation.status_code == 429
        assert api.get("/api/expenses", headers=header_a).status_code == 200
        other = api.get("/api/budget", headers=header_control).json()
        assert other["requests"] == 0 and other["tokens_charged"] == 0
        assert other["model_requests"] == 0
        model_request_test = inside(f"""
import json,httpx
from backend.security import service_headers
with httpx.Client(headers=service_headers({user_b['id']}),timeout=20) as client:
    for _ in range({rules['model_request_limit']}+1):
        r=client.post('http://expense_store:8080/limits/reserve',
            json={{'company_id':{fixture['company_id']},'tokens':1}})
        r.raise_for_status()
        data=r.json()
        if not data['allowed']:
            assert data['reason']=='daily_model_requests',data
            break
        r=client.post('http://expense_store:8080/limits/'+data['reservation_id']+'/settle',
            json={{'actual_tokens':0}})
        r.raise_for_status()
    else: raise AssertionError('No model request cap')
print(json.dumps({{'model_request_limit_enforced':True}}))
""")
        before_restart = api.get("/api/budget", headers=header_a).json()
        subprocess.run([*command, "restart", "expense_store"], check=True, capture_output=True)
        deadline = time.monotonic() + 40
        while True:
            restored = api.get("/api/budget", headers=header_a)
            if restored.status_code == 200:
                break
            assert time.monotonic() < deadline, "Store restart did not recover"
            time.sleep(1)
        for key in ("requests", "model_requests", "tokens_charged", "tokens_reserved"):
            assert restored.json()[key] == before_restart[key]
        denied_after_restart = internal(
            "/limits/reserve",
            {"company_id": fixture["company_id"], "tokens": rules["token_limit"] + 1},
            uid=user_a["id"],
        )
        assert not denied_after_restart["allowed"]

        deadline = time.monotonic() + 100
        delivered = []
        while time.monotonic() < deadline:
            delivered = internal("/events", method="GET", target="alert_sink")
            firing = {r["alertname"] for r in delivered if r["state"] == "firing"}
            if {"RddhTokenBudgetWarning", "RddhTokenBudgetCritical"} <= firing:
                break
            time.sleep(2)
        else:
            raise AssertionError(f"No actual delivered budget alerts: {delivered}")
        deadline = time.monotonic() + 35
        while True:
            targets = query(prom, 'up{job="rddh"}')
            if (
                len(targets) == 6
                and all(float(t["value"][1]) == 1 for t in targets)
                and query(prom, 'rddh_guard_denials_total{reason="daily_tokens"}')
            ):
                break
            assert time.monotonic() < deadline, "Metrics did not recover after store restart"
            time.sleep(2)
        dashboard = grafana.get("/api/dashboards/uid/rddh-overview")
        dashboard.raise_for_status()
        sources = grafana.get("/api/datasources").json()
        assert {s["uid"] for s in sources} >= {"prometheus", "loki", "jaeger", "alertmanager"}
        logs = grafana.get(
            "/api/datasources/proxy/uid/loki/loki/api/v1/query_range",
            params={"query": '{job="rddh"} | json | event="limit.denied"', "limit": 20},
        )
        logs.raise_for_status()
        assert logs.json()["data"]["result"], "Limit denial missing in Loki"
        traces = grafana.get(
            "/api/datasources/proxy/uid/jaeger/api/traces",
            params={"service": "rddh-llm-adapter", "limit": 20},
        )
        traces.raise_for_status()
        assert traces.json()["data"], "LLM adapter trace missing in Jaeger"
        result = {
            "tenant_id": fixture["company_id"],
            "concurrent_reservations": concurrency,
            "idempotent_settlement": True,
            "request_limit_http": 429,
            "read_access_after_limit": True,
            "tenant_and_role_denials": True,
            "other_user_budget_unaffected": True,
            "token_limit_denied": True,
            "model_request_limit_enforced": model_request_test["model_request_limit_enforced"],
            "budget_persisted_after_restart": True,
            "fallback_requires_review": True,
            "exporters_up": len(targets),
            "alerts_delivered": sorted({r["alertname"] for r in delivered}),
            "loki_limit_logs": True,
            "jaeger_traces": True,
            "grafana_dashboard": True,
            "note": "Synthetic tenant usage triggers alerts; no real inference/cost is claimed",
        }
        output = Path(args.report)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(json.dumps(result))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", default=".env.staging")
    parser.add_argument("--project", default="rddh-staging")
    parser.add_argument("--report", default="reports/lab4/infrastructure-smoke.json")
    run(parser.parse_args())
