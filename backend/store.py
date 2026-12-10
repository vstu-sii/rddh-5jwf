"""Единственный владелец PostgreSQL и S3 (ADR-0002)."""

import base64
import hashlib
import os
import uuid
from contextlib import asynccontextmanager

import boto3
import psycopg
from botocore.config import Config
from botocore.exceptions import ClientError, ConnectionError, HTTPClientError
from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from backend.guards.policy import require_role
from backend.limits import ledger
from backend.migrate import migrate
from backend.models import Confirmation, Decision, Login, MissingReceipt, RegistryPeriod
from backend.observability import BUDGET_RATIO, RESERVED, event, instrument
from backend.security import check_password, internal, password_hash, setting


def connection():
    with psycopg.connect(
        os.environ["DATABASE_URL"],
        row_factory=dict_row,
        connect_timeout=int(os.getenv("DB_CONNECT_TIMEOUT_SECONDS", "3")),
        options="-c statement_timeout=10000 -c lock_timeout=3000",
    ) as conn:
        yield conn


def s3():
    return boto3.client(
        "s3",
        endpoint_url=os.getenv("S3_ENDPOINT", "http://receipt-files:8333"),
        aws_access_key_id=os.getenv("S3_ACCESS_KEY", "rddh"),
        aws_secret_access_key=os.getenv("S3_SECRET_KEY", "rddh-local-secret"),
        region_name="us-east-1",
        config=Config(connect_timeout=3, read_timeout=5, retries={"max_attempts": 1}),
    )


def bucket():
    return os.getenv("S3_BUCKET", "receipts")


def seed():
    """Синтетическая компания. Пароли задаются окружением, хранятся хеши."""
    with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(531004)")
        if conn.execute("SELECT 1 FROM company LIMIT 1").fetchone():
            return
        company_id = conn.execute(
            "INSERT INTO company(name) VALUES ('ООО Пример') RETURNING id"
        ).fetchone()["id"]
        for email, name, role, key in (
            ("employee@example.test", "Анна Смирнова", "employee", "EMPLOYEE_PASSWORD"),
            ("accountant@example.test", "Бухгалтер", "accountant", "ACCOUNTANT_PASSWORD"),
        ):
            conn.execute(
                "INSERT INTO app_user(company_id,email,full_name,role,password_hash) "
                "VALUES (%s,%s,%s,%s,%s)",
                (company_id, email, name, role, password_hash(setting(key, "demo-password"))),
            )
        for code, name, eligible in (
            ("english", "Обучение / Английский язык", True),
            ("courses", "Обучение / Онлайн-курсы", True),
            ("books", "Обучение / Профессиональная литература", True),
            ("conferences", "Обучение / Конференции", True),
            ("fitness", "Здоровье и спорт / Фитнес", True),
            ("swimming", "Здоровье и спорт / Плавание", True),
            ("massage", "Здоровье и спорт / Массаж", False),
            ("pharmacy", "Здоровье и спорт / Аптека", False),
            ("equipment", "Здоровье и спорт / Экипировка", False),
            ("food", "Питание / Рестораны", False),
            ("stationery", "Прочее / Канцелярия", False),
            ("other", "Прочее", False),
        ):
            conn.execute(
                "INSERT INTO expense_category(company_id,code,name,is_reimbursable) "
                "VALUES (%s,%s,%s,%s)",
                (company_id, code, name, eligible),
            )


@asynccontextmanager
async def lifespan(app):
    ledger.policy()
    migrate()
    seed()
    try:
        s3().create_bucket(Bucket=bucket())
    except ClientError as exc:
        if exc.response["Error"]["Code"] not in ("BucketAlreadyOwnedByYou", "BucketAlreadyExists"):
            raise
    yield


app = FastAPI(title="RDDH Expense Store", lifespan=lifespan, dependencies=[Depends(internal)])
instrument(app, "expense_store")


@app.exception_handler(psycopg.OperationalError)
@app.exception_handler(psycopg.InterfaceError)
@app.exception_handler(psycopg.errors.QueryCanceled)
@app.exception_handler(psycopg.errors.LockNotAvailable)
@app.exception_handler(ConnectionError)
@app.exception_handler(HTTPClientError)
@app.exception_handler(ClientError)
async def dependency_unavailable(request, exc):
    # No query, DSN, exception string or request payload in the response/log.
    event("expense_store", "dependency.unavailable", reason=type(exc).__name__)
    return JSONResponse(
        status_code=503,
        content={"detail": "Хранилище временно недоступно. Повторите запрос"},
        headers={"Retry-After": "3"},
    )


def actor(conn=Depends(connection), x_user_id: int = Header()) -> dict:
    user = conn.execute(
        "SELECT id,company_id,role,full_name FROM app_user WHERE id=%s AND is_active",
        (x_user_id,),
    ).fetchone()
    if not user:
        raise HTTPException(401, "Учётная запись не найдена")
    return user


def accountant(user):
    require_role(user, "accountant", "accounting")


def expense(conn, expense_id, user, lock=False):
    row = conn.execute(
        "SELECT * FROM expense WHERE id=%s AND company_id=%s" + (" FOR UPDATE" if lock else ""),
        (expense_id, user["company_id"]),
    ).fetchone()
    if not row or (user["role"] == "employee" and row["employee_id"] != user["id"]):
        raise HTTPException(404, "Расход не найден")
    return row


def log(conn, expense_id, old, new, user=None, comment=None):
    conn.execute(
        "INSERT INTO expense_status_log"
        "(expense_id,from_status,to_status,actor_id,actor_kind,comment) VALUES (%s,%s,%s,%s,%s,%s)",
        (
            expense_id,
            old,
            new,
            user["id"] if user else None,
            user["role"] if user else "system",
            comment,
        ),
    )


@app.get("/health")
def health(conn=Depends(connection)):
    conn.execute("SELECT 1")
    s3().head_bucket(Bucket=bucket())
    return {"status": "ok"}


@app.post("/login")
def login(body: Login, conn=Depends(connection)):
    user = conn.execute(
        "SELECT id,full_name,role,password_hash FROM app_user WHERE email=%s AND is_active",
        (body.email,),
    ).fetchone()
    if not user or not check_password(body.password, user["password_hash"]):
        raise HTTPException(401, "Неверная почта или пароль")
    return {k: user[k] for k in ("id", "full_name", "role")}


@app.get("/me")
def me(user=Depends(actor)):
    return user


@app.get("/categories")
def categories(user=Depends(actor), conn=Depends(connection)):
    return conn.execute(
        "SELECT id,code,name,is_reimbursable FROM expense_category "
        "WHERE company_id=%s AND is_active ORDER BY id",
        (user["company_id"],),
    ).fetchall()


@app.get("/expenses")
def expenses(user=Depends(actor), conn=Depends(connection)):
    return conn.execute(
        "SELECT e.*,c.name AS category,m.canonical_name AS merchant_canonical,"
        "u.full_name AS employee_name FROM expense e "
        "LEFT JOIN expense_category c ON c.id=e.category_id "
        "LEFT JOIN merchant m ON m.id=e.merchant_id JOIN app_user u ON u.id=e.employee_id "
        "WHERE e.company_id=%s AND (%s='accountant' OR e.employee_id=%s) "
        "ORDER BY e.created_at DESC LIMIT 500",
        (user["company_id"], user["role"], user["id"]),
    ).fetchall()


@app.get("/expenses/{expense_id}")
def detail(expense_id: int, user=Depends(actor), conn=Depends(connection)):
    row = expense(conn, expense_id, user)
    row["items"] = conn.execute(
        "SELECT * FROM expense_item WHERE expense_id=%s ORDER BY id", (expense_id,)
    ).fetchall()
    row["history"] = conn.execute(
        "SELECT * FROM expense_status_log WHERE expense_id=%s ORDER BY id", (expense_id,)
    ).fetchall()
    row["runs"] = conn.execute(
        "SELECT * FROM recognition_run WHERE expense_id=%s ORDER BY id", (expense_id,)
    ).fetchall()
    row["files"] = conn.execute(
        "SELECT id,mime_type,bytes_stored FROM receipt_file WHERE expense_id=%s", (expense_id,)
    ).fetchall()
    return row


@app.post("/expenses", status_code=202)
def upload(file: UploadFile = File(), user=Depends(actor), conn=Depends(connection)):
    require_role(user, "employee", "upload")
    data = file.file.read(5_242_881)
    if len(data) > 5_242_880:
        raise HTTPException(413, "Максимальный размер чека — 5 МБ")
    mime = next(
        (
            mime
            for prefix, mime in (
                (b"%PDF-", "application/pdf"),
                (b"\x89PNG\r\n\x1a\n", "image/png"),
                (b"\xff\xd8\xff", "image/jpeg"),
            )
            if data.startswith(prefix)
        ),
        None,
    )
    if not mime:
        raise HTTPException(415, "Поддерживаются PDF, JPEG и PNG")
    digest = hashlib.sha256(data).hexdigest()
    # Lock serializes equal uploads, including concurrent requests.
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (int(digest[:15], 16),))
    duplicate = conn.execute(
        "SELECT 1 FROM receipt_file f JOIN expense e ON e.id=f.expense_id "
        "WHERE e.company_id=%s AND f.sha256=%s",
        (user["company_id"], digest),
    ).fetchone()
    if duplicate:
        raise HTTPException(409, "Этот файл уже загружен в компании")
    key = f"{user['company_id']}/{uuid.uuid4().hex}"
    s3().put_object(Bucket=bucket(), Key=key, Body=data, ContentType=mime)
    row = conn.execute(
        "INSERT INTO expense(company_id,employee_id,status) VALUES (%s,%s,'processing') "
        "RETURNING *",
        (user["company_id"], user["id"]),
    ).fetchone()
    conn.execute(
        "INSERT INTO receipt_file(expense_id,kind,storage_key,mime_type,sha256,"
        "bytes_original,bytes_stored) VALUES (%s,%s,%s,%s,%s,%s,%s)",
        (
            row["id"],
            "pdf" if mime == "application/pdf" else "photo",
            key,
            mime,
            digest,
            len(data),
            len(data),
        ),
    )
    conn.execute("INSERT INTO recognition_job(expense_id) VALUES (%s)", (row["id"],))
    log(conn, row["id"], None, "processing", user, "Файл принят")
    return row


@app.post("/expenses/no-receipt", status_code=201)
def no_receipt(body: MissingReceipt, user=Depends(actor), conn=Depends(connection)):
    require_role(user, "employee", "no_receipt")
    row = conn.execute(
        "INSERT INTO expense(company_id,employee_id,status,no_receipt,amount_kopecks,"
        "purchased_at,employee_comment) VALUES (%s,%s,'no_receipt',true,%s,%s,%s) RETURNING *",
        (
            user["company_id"],
            user["id"],
            body.amount_kopecks,
            body.purchased_at,
            body.employee_comment,
        ),
    ).fetchone()
    log(conn, row["id"], None, "no_receipt", user, "Без документа; в выплату не включается")
    return row


@app.get("/expenses/{expense_id}/file")
def receipt(expense_id: int, user=Depends(actor), conn=Depends(connection)):
    expense(conn, expense_id, user)
    row = conn.execute(
        "SELECT * FROM receipt_file WHERE expense_id=%s ORDER BY id LIMIT 1", (expense_id,)
    ).fetchone()
    if not row:
        raise HTTPException(404, "Файл не найден")
    data = s3().get_object(Bucket=bucket(), Key=row["storage_key"])["Body"].read()
    return {"mime_type": row["mime_type"], "data": base64.b64encode(data).decode()}


@app.post("/expenses/{expense_id}/submit")
def submit(expense_id: int, body: Confirmation, user=Depends(actor), conn=Depends(connection)):
    row = expense(conn, expense_id, user, lock=True)
    if user["role"] != "employee" or row["status"] != "recognized":
        raise HTTPException(409, "Отправить можно только распознанный расход сотрудника")
    category = conn.execute(
        "SELECT * FROM expense_category WHERE id=%s AND company_id=%s AND is_active",
        (body.category_id, user["company_id"]),
    ).fetchone()
    if not category:
        raise HTTPException(422, "Категория отсутствует в политике компании")
    changed = (
        row["category_id"] != body.category_id
        or row["amount_kopecks"] != body.amount_kopecks
        or row["merchant_raw"] != body.merchant_raw
        or (row["purchased_at"] is None or row["purchased_at"].date() != body.purchased_at)
    )
    review = row["needs_review"] or changed or not category["is_reimbursable"]
    status = "in_review" if review else "submitted"
    conn.execute(
        "UPDATE expense SET merchant_raw=%s,amount_kopecks=%s,purchased_at=%s,category_id=%s,"
        "employee_comment=%s,is_reimbursable=%s,needs_review=%s,review_reason=%s,"
        "status=%s,submitted_at=now(),updated_at=now() WHERE id=%s",
        (
            body.merchant_raw,
            body.amount_kopecks,
            body.purchased_at,
            body.category_id,
            body.employee_comment,
            category["is_reimbursable"],
            review,
            row["review_reason"] or ("Изменение полей / проверка политики" if review else None),
            status,
            expense_id,
        ),
    )
    log(conn, expense_id, row["status"], status, user, body.employee_comment)
    return {"id": expense_id, "status": status}


@app.post("/expenses/{expense_id}/decision")
def decide(expense_id: int, body: Decision, user=Depends(actor), conn=Depends(connection)):
    accountant(user)
    row = expense(conn, expense_id, user, lock=True)
    if row["status"] not in ("submitted", "in_review", "no_receipt"):
        raise HTTPException(409, "Расход уже решён или ещё не отправлен")
    if body.status == "approved" and (row["no_receipt"] or not row["amount_kopecks"]):
        raise HTTPException(409, "Без чека и суммы одобрить нельзя")
    if body.status == "approved":
        items = conn.execute(
            "SELECT id,amount_kopecks FROM expense_item WHERE expense_id=%s", (expense_id,)
        ).fetchall()
        if items and sum(i["amount_kopecks"] for i in items) != row["amount_kopecks"]:
            raise HTTPException(409, "Сумма позиций не совпадает с итогом; требуется сверка")
    if body.status == "approved" and body.included_item_ids is not None:
        selected = set(body.included_item_ids)
        if not selected or not selected <= {i["id"] for i in items}:
            raise HTTPException(422, "Выберите позиции этого чека")
        conn.execute(
            "UPDATE expense_item SET is_reimbursable=(id=ANY(%s)) WHERE expense_id=%s",
            (list(selected), expense_id),
        )
    elif body.status == "approved":
        conn.execute(
            "UPDATE expense_item SET is_reimbursable=true WHERE expense_id=%s", (expense_id,)
        )
    conn.execute(
        "UPDATE expense SET status=%s,rejection_reason=%s,decided_by=%s,decided_at=now(),"
        "updated_at=now(),is_reimbursable=%s WHERE id=%s",
        (
            body.status,
            body.reason if body.status == "rejected" else None,
            user["id"],
            body.status == "approved",
            expense_id,
        ),
    )
    log(conn, expense_id, row["status"], body.status, user, body.reason)
    return {"id": expense_id, "status": body.status}


@app.post("/registries", status_code=201)
def registry(body: RegistryPeriod, user=Depends(actor), conn=Depends(connection)):
    accountant(user)
    if body.period_end < body.period_start:
        raise HTTPException(422, "Конец периода раньше начала")
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (user["company_id"],))
    if conn.execute(
        "SELECT 1 FROM registry WHERE company_id=%s AND period_start=%s AND period_end=%s",
        (user["company_id"], body.period_start, body.period_end),
    ).fetchone():
        raise HTTPException(409, "Реестр за этот период уже существует")
    rows = conn.execute(
        "SELECT * FROM expense WHERE company_id=%s AND purchased_at >= %s::date "
        "AND purchased_at < (%s::date + 1) AND status IN "
        "('approved','rejected','in_review','submitted','no_receipt') FOR UPDATE",
        (user["company_id"], body.period_start, body.period_end),
    ).fetchall()
    reg = conn.execute(
        "INSERT INTO registry(company_id,period_start,period_end,created_by) "
        "VALUES (%s,%s,%s,%s) RETURNING *",
        (user["company_id"], body.period_start, body.period_end, user["id"]),
    ).fetchone()
    total = 0
    for row in rows:
        included = row["status"] == "approved"
        amount = row["amount_kopecks"] or 0
        partial = conn.execute(
            "SELECT sum(amount_kopecks) AS total FROM expense_item "
            "WHERE expense_id=%s AND is_reimbursable",
            (row["id"],),
        ).fetchone()["total"]
        if included and partial is not None:
            amount = int(partial)
        exclusion = None if included else row["rejection_reason"] or "Нет одобрения / документа"
        if included and amount != row["amount_kopecks"]:
            decision = conn.execute(
                "SELECT comment FROM expense_status_log WHERE expense_id=%s AND "
                "to_status='approved' ORDER BY id DESC LIMIT 1",
                (row["id"],),
            ).fetchone()
            exclusion = (
                f"Частичная компенсация; исключено {row['amount_kopecks'] - amount} коп. "
                + (decision["comment"] if decision else "")
            )
        conn.execute(
            "INSERT INTO registry_item(registry_id,expense_id,included,amount_kopecks,"
            "exclusion_reason) VALUES (%s,%s,%s,%s,%s)",
            (
                reg["id"],
                row["id"],
                included,
                amount,
                exclusion,
            ),
        )
        if included:
            total += amount
            conn.execute(
                "UPDATE expense SET status='in_registry',updated_at=now() WHERE id=%s", (row["id"],)
            )
            log(conn, row["id"], "approved", "in_registry", user, f"Реестр №{reg['id']}")
    conn.execute("UPDATE registry SET total_kopecks=%s WHERE id=%s", (total, reg["id"]))
    return {**reg, "total_kopecks": total}


@app.get("/registries")
def registries(user=Depends(actor), conn=Depends(connection)):
    accountant(user)
    return conn.execute(
        "SELECT * FROM registry WHERE company_id=%s ORDER BY id DESC", (user["company_id"],)
    ).fetchall()


@app.get("/registries/{registry_id}")
def registry_detail(registry_id: int, user=Depends(actor), conn=Depends(connection)):
    accountant(user)
    reg = conn.execute(
        "SELECT * FROM registry WHERE id=%s AND company_id=%s", (registry_id, user["company_id"])
    ).fetchone()
    if not reg:
        raise HTTPException(404, "Реестр не найден")
    reg["items"] = conn.execute(
        "SELECT ri.*,u.full_name,e.merchant_raw FROM registry_item ri "
        "JOIN expense e ON e.id=ri.expense_id JOIN app_user u ON u.id=e.employee_id "
        "WHERE registry_id=%s ORDER BY expense_id",
        (registry_id,),
    ).fetchall()
    return reg


@app.post("/jobs/claim")
def claim(conn=Depends(connection)):
    row = conn.execute(
        "SELECT * FROM recognition_job WHERE state='pending' OR "
        "(state='running' AND lease_until < now()) ORDER BY created_at "
        "FOR UPDATE SKIP LOCKED LIMIT 1"
    ).fetchone()
    if not row:
        return None
    conn.execute(
        "UPDATE recognition_job SET state='running',lease_until=now()+interval '120 seconds' "
        "WHERE expense_id=%s",
        (row["expense_id"],),
    )
    e = conn.execute("SELECT * FROM expense WHERE id=%s", (row["expense_id"],)).fetchone()
    f = conn.execute(
        "SELECT * FROM receipt_file WHERE expense_id=%s LIMIT 1", (e["id"],)
    ).fetchone()
    data = s3().get_object(Bucket=bucket(), Key=f["storage_key"])["Body"].read()
    cats = conn.execute(
        "SELECT id,name,is_reimbursable FROM expense_category " "WHERE company_id=%s AND is_active",
        (e["company_id"],),
    ).fetchall()
    return {
        "expense": e,
        "file_id": f["id"],
        "mime_type": f["mime_type"],
        "data": base64.b64encode(data).decode(),
        "categories": cats,
        "user_id": e["employee_id"],
        "company_id": e["company_id"],
    }


@app.post("/limits/request")
def request_budget(user=Depends(actor), conn=Depends(connection)):
    return ledger.consume_request(conn, user)


@app.get("/limits/status")
def budget_status(user=Depends(actor), conn=Depends(connection)):
    return {**ledger.account(conn, user["id"]), **ledger.policy()}


@app.post("/limits/reserve")
def reserve_budget(body: dict, user=Depends(actor), conn=Depends(connection)):
    if body.get("company_id") != user["company_id"]:
        raise HTTPException(403, "Budget tenant mismatch")
    requested = body.get("tokens")
    if type(requested) is not int or not 1 <= requested <= 10_000_000:
        raise HTTPException(422, "Invalid token reservation")
    return ledger.reserve(conn, user, requested)


@app.post("/limits/{reservation_id}/settle")
def settle_budget(
    reservation_id: uuid.UUID, body: dict, user=Depends(actor), conn=Depends(connection)
):
    owner = conn.execute(
        "SELECT user_id FROM llm_token_reservation WHERE id=%s", (reservation_id,)
    ).fetchone()
    if not owner or owner["user_id"] != user["id"]:
        raise HTTPException(404, "Reservation not found")
    actual = body.get("actual_tokens")
    if actual is not None and (type(actual) is not int or not 0 <= actual <= 10_000_000):
        raise HTTPException(422, "Invalid actual token usage")
    return ledger.settle(conn, reservation_id, actual)


def usage_metric(kind):
    try:
        with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
            row = conn.execute(
                "SELECT coalesce(max(requests),0), "
                "coalesce(max(tokens_charged+tokens_reserved),0),coalesce(sum(tokens_reserved),0), "
                "coalesce(max(model_requests),0) "
                "FROM user_daily_usage WHERE day=(now() AT TIME ZONE 'UTC')::date"
            ).fetchone()
        RESERVED.set(row[2])
        column, limit = {
            "requests": (0, "request_limit"),
            "tokens": (1, "token_limit"),
            "model_requests": (3, "model_request_limit"),
        }[kind]
        return float(row[column]) / ledger.policy()[limit]
    except (psycopg.Error, KeyError):
        event("expense_store", "metrics.database_unavailable")
        return float("nan")


for _kind in ("requests", "tokens", "model_requests"):
    BUDGET_RATIO.labels(_kind).set_function(lambda kind=_kind: usage_metric(kind))


@app.post("/jobs/{expense_id}/complete")
def complete(expense_id: int, body: dict, conn=Depends(connection)):
    job = conn.execute(
        "SELECT * FROM recognition_job WHERE expense_id=%s FOR UPDATE", (expense_id,)
    ).fetchone()
    if not job:
        raise HTTPException(404, "Задача не найдена")
    if job["state"] == "done":
        return {"status": "already_done"}
    row = conn.execute("SELECT * FROM expense WHERE id=%s FOR UPDATE", (expense_id,)).fetchone()
    fiscal_fn = (body.get("fiscal_fn") or "").strip() or None
    fiscal_fd = (body.get("fiscal_fd") or "").strip() or None
    fiscal_fp = (body.get("fiscal_fp") or "").strip() or None
    if fiscal_fn and fiscal_fd and fiscal_fp:
        # AT-21 / UC-06: дедупликация по фискальным реквизитам (ФН+ФД+ФП).
        # Один и тот же чек, сфотографированный повторно (другой файл, те же
        # реквизиты), не должен создавать второй расход.
        dup = conn.execute(
            "SELECT id FROM expense WHERE fiscal_fn=%s AND fiscal_fd=%s AND fiscal_fp=%s "
            "AND duplicate_of IS NULL AND id <> %s",
            (fiscal_fn, fiscal_fd, fiscal_fp, expense_id),
        ).fetchone()
        if dup:
            conn.execute(
                "UPDATE expense SET status='rejected', duplicate_of=%s, "
                "rejection_reason=%s, updated_at=now() WHERE id=%s",
                (dup["id"], f"Дубликат расхода #{dup['id']} (ФН+ФД+ФП)", expense_id),
            )
            conn.execute(
                "UPDATE recognition_job SET state='done', lease_until=NULL WHERE expense_id=%s",
                (expense_id,),
            )
            log(conn, expense_id, "processing", "rejected", comment="Дубликат по ФН+ФД+ФП")
            return {"status": "duplicate", "duplicate_of": dup["id"]}
    category = conn.execute(
        "SELECT * FROM expense_category WHERE id=%s AND company_id=%s",
        (body.get("category_id"), row["company_id"]),
    ).fetchone()
    reasons = body.get("reasons") or []
    review = bool(body.get("needs_review", True)) or not category
    if review and not reasons:
        reasons = ["Требуется проверка распознавания"]
    merchant_id = None
    if body.get("accepted") and body.get("merchant_canonical"):
        merchant_id = conn.execute(
            "INSERT INTO merchant(canonical_name) VALUES (%s) "
            "ON CONFLICT(canonical_name) DO UPDATE SET canonical_name=excluded.canonical_name "
            "RETURNING id",
            (body["merchant_canonical"],),
        ).fetchone()["id"]
    conn.execute(
        "UPDATE expense SET status='recognized',merchant_raw=%s,amount_kopecks=%s,"
        "purchased_at=%s,category_id=%s,confidence=%s,needs_review=%s,review_reason=%s,merchant_id=%s,"
        "fiscal_fn=%s,fiscal_fd=%s,fiscal_fp=%s,updated_at=now() WHERE id=%s",
        (
            body.get("merchant_raw"),
            body.get("amount_kopecks"),
            body.get("purchased_at"),
            category["id"] if category else None,
            body.get("confidence"),
            review,
            "; ".join(reasons) if review else None,
            merchant_id,
            fiscal_fn,
            fiscal_fd,
            fiscal_fp,
            expense_id,
        ),
    )
    for item in body.get("items") or []:
        conn.execute(
            "INSERT INTO expense_item(expense_id,name,price_kopecks,amount_kopecks) "
            "VALUES (%s,%s,%s,%s)",
            (expense_id, item["name"], item["amount_kopecks"], item["amount_kopecks"]),
        )
    conn.execute(
        "INSERT INTO recognition_run(expense_id,receipt_file_id,source,llm_provider,llm_model,"
        "prompt_version,tokens_in,tokens_out,t_classify_ms,t_total_ms,json_valid,degraded,error,"
        "raw_result) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (
            expense_id,
            body["file_id"],
            body["source"],
            body.get("llm_provider"),
            body.get("llm_model"),
            body.get("prompt_version"),
            body.get("tokens_in"),
            body.get("tokens_out"),
            body.get("t_classify_ms"),
            body["t_total_ms"],
            body.get("json_valid", False),
            body.get("degraded", True),
            body.get("error"),
            Jsonb(body),
        ),
    )
    conn.execute(
        "UPDATE recognition_job SET state='done',lease_until=NULL WHERE expense_id=%s",
        (expense_id,),
    )
    log(conn, expense_id, "processing", "recognized", comment="; ".join(reasons) or "Распознано")
    return {"status": "saved"}
