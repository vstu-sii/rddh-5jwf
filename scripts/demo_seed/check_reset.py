"""Two resets with a real foreign-tenant sentinel; does not delete that sentinel."""

import argparse
import json
import time

from scripts.demo_seed.data import reset
from scripts.demo_seed.environment import DemoEnvironment
from scripts.lab5.common import now, save


def run(args):
    env = DemoEnvironment(args.env_file, args.project)
    env.ready()
    sentinel = env.inside("""
import os,json,uuid,psycopg
from backend.security import password_hash
with psycopg.connect(os.environ['DATABASE_URL']) as conn:
    company=conn.execute('INSERT INTO company(name) VALUES (%s) RETURNING id',
        ('Lab6 reset guard '+uuid.uuid4().hex,)).fetchone()[0]
    user=conn.execute("INSERT INTO app_user(company_id,email,full_name,role,password_hash) "
        "VALUES (%s,%s,'Reset sentinel','employee',%s) RETURNING id",
        (company,uuid.uuid4().hex+'@example.test',password_hash(uuid.uuid4().hex))).fetchone()[0]
    expense=conn.execute("INSERT INTO expense"
        "(company_id,employee_id,status,no_receipt,amount_kopecks) "
        "VALUES (%s,%s,'no_receipt',true,1) RETURNING id",(company,user)).fetchone()[0]
print(json.dumps({'company':company,'expense':expense}))
""")
    results = []
    for _ in range(2):
        started = time.monotonic()
        state = reset(env)
        actual = env.inside(f"""
import json,os,psycopg
with psycopg.connect(os.environ['DATABASE_URL']) as conn:
    count=conn.execute('SELECT count(*) FROM expense WHERE company_id=%s',
        ({state['company_id']},)).fetchone()[0]
    registries=conn.execute('SELECT count(*),coalesce(sum(total_kopecks),0) '
        'FROM registry WHERE company_id=%s',({state['company_id']},)).fetchone()
    other=conn.execute('SELECT count(*) FROM expense WHERE id=%s AND company_id=%s',
        ({sentinel['expense']},{sentinel['company']})).fetchone()[0]
print(json.dumps({{'expenses':count,'registries':registries[0],'registry_total':int(registries[1]),'sentinel_preserved':other==1}}))
""")
        assert actual == {
            "expenses": 7,
            "registries": 1,
            "registry_total": 900000,
            "sentinel_preserved": True,
        }
        results.append({**actual, "elapsed_seconds": time.monotonic() - started})
    result = {
        "checked_at": now(),
        "resets": results,
        "scoped_reset_verified": True,
        "sentinel_tenant": sentinel["company"],
        "note": "Synthetic sentinel remains outside the demo company",
    }
    save(args.report, result)
    print(json.dumps(result))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", default=".env.demo")
    parser.add_argument("--project", default="rddh-demo")
    parser.add_argument("--report", default="reports/lab6/reset-check.json")
    run(parser.parse_args())
