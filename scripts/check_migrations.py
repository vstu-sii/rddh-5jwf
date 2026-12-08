"""Приёмка миграций на отдельной новой БД того же локального PostgreSQL.

docker compose exec -T expense_store python < scripts/check_migrations.py
Требует право CREATE DATABASE; основную БД не меняет. Проверочная БД остаётся.
"""

import json
import os
import uuid

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from backend.migrate import migrate

test_name = "lab3_check_" + uuid.uuid4().hex[:10]
with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
    conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(test_name)))
os.environ["DATABASE_URL"] = make_conninfo(os.environ["DATABASE_URL"], dbname=test_name)
migrate()
with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
    conn.execute("INSERT INTO company(name) VALUES ('Migration acceptance')")
migrate()
with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
    versions = conn.execute("SELECT count(*) FROM schema_migration").fetchone()[0]
    preserved = conn.execute("SELECT name FROM company").fetchone()[0]
    assert versions == 2
    assert preserved == "Migration acceptance"
print(json.dumps({"fresh_database": True, "versions": versions, "rerun_preserved_data": True}))
