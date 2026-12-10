"""Executed through stdin INSIDE expense_store; no public reset route or DB credentials on host."""

import os

import boto3
import psycopg
from botocore.config import Config
from psycopg.rows import dict_row

from backend.security import password_hash


def reset(config):
    marker = config["marker"]
    if marker != "РДДХ — демонстрация (синтетические данные)":
        raise ValueError("Unexpected demo tenant marker")
    deleted_keys = []
    with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(620026)")
        companies = conn.execute("SELECT id FROM company WHERE name=%s", (marker,)).fetchall()
        if len(companies) > 1:
            raise ValueError("Ambiguous demo tenant: refusing reset")
        company_id = (
            companies[0]["id"]
            if companies
            else conn.execute(
                "INSERT INTO company(name) VALUES (%s) RETURNING id", (marker,)
            ).fetchone()["id"]
        )
        other_before = conn.execute(
            "SELECT count(*) AS n FROM expense WHERE company_id<>%s", (company_id,)
        ).fetchone()["n"]
        deleted_keys = [
            row["storage_key"]
            for row in conn.execute(
                "SELECT f.storage_key FROM receipt_file f JOIN expense e ON e.id=f.expense_id "
                "WHERE e.company_id=%s",
                (company_id,),
            ).fetchall()
        ]
        if any(not key.startswith(f"{company_id}/") for key in deleted_keys):
            raise ValueError("Refusing S3 deletion outside demo company prefix")
        conn.execute("DELETE FROM registry WHERE company_id=%s", (company_id,))
        # Remove rerun links and recognition rows before receipt_file FK targets.
        conn.execute(
            "UPDATE recognition_run SET rerun_of=NULL WHERE expense_id IN "
            "(SELECT id FROM expense WHERE company_id=%s)",
            (company_id,),
        )
        conn.execute(
            "DELETE FROM recognition_run WHERE expense_id IN "
            "(SELECT id FROM expense WHERE company_id=%s)",
            (company_id,),
        )
        conn.execute("DELETE FROM expense WHERE company_id=%s", (company_id,))
        conn.execute(
            "DELETE FROM llm_token_reservation WHERE user_id IN "
            "(SELECT id FROM app_user WHERE company_id=%s)",
            (company_id,),
        )
        conn.execute(
            "DELETE FROM user_daily_usage WHERE user_id IN "
            "(SELECT id FROM app_user WHERE company_id=%s)",
            (company_id,),
        )
        users = {}
        for who, account in config["accounts"].items():
            existing = conn.execute(
                "SELECT company_id FROM app_user WHERE email=%s", (account["email"],)
            ).fetchone()
            if existing and existing["company_id"] != company_id:
                raise ValueError("Demo email belongs to a different company")
            secret = (
                config["accountant_password"]
                if who == "accountant"
                else config["employee_password"]
            )
            users[who] = conn.execute(
                "INSERT INTO app_user(company_id,email,full_name,role,password_hash) "
                "VALUES (%s,%s,%s,%s,%s) ON CONFLICT(email) DO UPDATE SET "
                "password_hash=excluded.password_hash,full_name=excluded.full_name,"
                "role=excluded.role,is_active=true "
                "RETURNING id",
                (
                    company_id,
                    account["email"],
                    account["name"],
                    account["role"],
                    password_hash(secret),
                ),
            ).fetchone()["id"]
        categories = {}
        for code, name, eligible in (
            ("english", "Обучение / Английский язык", True),
            ("fitness", "Здоровье и спорт / Фитнес", True),
            ("food", "Питание / Рестораны", False),
            ("other", "Прочее", False),
        ):
            categories[code] = conn.execute(
                "INSERT INTO expense_category(company_id,code,name,is_reimbursable) "
                "VALUES (%s,%s,%s,%s) ON CONFLICT(company_id,code) DO UPDATE SET "
                "name=excluded.name,is_reimbursable=excluded.is_reimbursable RETURNING id",
                (company_id, code, name, eligible),
            ).fetchone()["id"]
        other_after = conn.execute(
            "SELECT count(*) AS n FROM expense WHERE company_id<>%s", (company_id,)
        ).fetchone()["n"]
        assert other_before == other_after, "Other tenant rows changed"
    failures = []
    client = boto3.client(
        "s3",
        endpoint_url=os.getenv("S3_ENDPOINT", "http://receipt-files:8333"),
        aws_access_key_id=os.getenv("S3_ACCESS_KEY", "rddh"),
        aws_secret_access_key=os.getenv("S3_SECRET_KEY", "rddh-local-secret"),
        region_name="us-east-1",
        config=Config(connect_timeout=3, read_timeout=5, retries={"max_attempts": 1}),
    )
    keys = sorted(set(deleted_keys + config.get("pending_keys", [])))
    for key in keys:
        if not key.startswith(f"{company_id}/"):
            raise ValueError("Invalid pending S3 cleanup prefix")
        try:
            client.delete_object(Bucket=os.getenv("S3_BUCKET", "receipts"), Key=key)
        except Exception:
            failures.append(key)
    return {
        "company_id": company_id,
        "users": users,
        "categories": categories,
        "other_tenant_expenses_preserved": other_before,
        "s3_objects_deleted": len(keys) - len(failures),
        "pending_keys": failures,
    }
