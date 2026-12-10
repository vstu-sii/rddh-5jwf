"""Scoped demo reset keeps other tenants and deletes its own receipt objects only."""

import os
import secrets
import uuid
from unittest.mock import Mock

import psycopg
import pytest

from scripts.demo_seed import store_seed
from scripts.demo_seed.environment import ACCOUNTS, MARKER

pytestmark = pytest.mark.skipif(
    not os.environ.get("DATABASE_URL"), reason="Requires PostgreSQL integration service"
)


def test_demo_reset_preserves_foreign_expenses_and_scopes_s3(monkeypatch, db):
    storage = Mock()
    monkeypatch.setattr(store_seed.boto3, "client", lambda *args, **kwargs: storage)
    config = {
        "marker": MARKER,
        "accounts": ACCOUNTS,
        "employee_password": secrets.token_hex(16),
        "accountant_password": secrets.token_hex(16),
    }
    state = store_seed.reset(config)
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        foreign_company = conn.execute(
            "INSERT INTO company(name) VALUES (%s) RETURNING id",
            ("Demo reset sentinel " + uuid.uuid4().hex,),
        ).fetchone()[0]
        foreign_user = conn.execute(
            "INSERT INTO app_user(company_id,email,full_name,role,password_hash) "
            "VALUES (%s,%s,'Sentinel','employee','unused') RETURNING id",
            (foreign_company, uuid.uuid4().hex + "@example.test"),
        ).fetchone()[0]
        sentinel = conn.execute(
            "INSERT INTO expense(company_id,employee_id,status,no_receipt,amount_kopecks) "
            "VALUES (%s,%s,'no_receipt',true,1) RETURNING id",
            (foreign_company, foreign_user),
        ).fetchone()[0]
        owned = conn.execute(
            "INSERT INTO expense(company_id,employee_id,status) "
            "VALUES (%s,%s,'recognized') RETURNING id",
            (state["company_id"], state["users"]["anna"]),
        ).fetchone()[0]
        key = f"{state['company_id']}/demo-reset-fixture"
        conn.execute(
            "INSERT INTO receipt_file(expense_id,kind,storage_key,mime_type,sha256,"
            "bytes_original,bytes_stored) "
            "VALUES (%s,'pdf',%s,'application/pdf',%s,5,5)",
            (owned, key, "a" * 64),
        )
        conn.execute(
            "INSERT INTO recognition_run(expense_id,source,degraded) VALUES (%s,'pdf_text',false)",
            (owned,),
        )
    result = store_seed.reset(config)
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        assert conn.execute("SELECT id FROM expense WHERE id=%s", (sentinel,)).fetchone()
        assert not conn.execute("SELECT id FROM expense WHERE id=%s", (owned,)).fetchone()
        assert (
            conn.execute(
                "SELECT count(*) FROM app_user WHERE company_id=%s", (state["company_id"],)
            ).fetchone()[0]
            == 3
        )
    storage.delete_object.assert_called_once_with(Bucket="receipts", Key=key)
    assert result["pending_keys"] == []
