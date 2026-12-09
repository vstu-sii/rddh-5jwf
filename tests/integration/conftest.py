"""Интеграционные тесты критичных UC против реального PostgreSQL.

Покрывают сценарии I-01..I-12 из docs/quality/test-plan.md §2: для них нужна
настоящая БД, которую поднимает сервис `postgres` в CI-джобе `integration`.
Схема накатывается `migrate()`, синтетическая компания — `seed()`. Объектное
хранилище S3 заменяется заглушкой в памяти: здесь проверяется целостность
денежных и реестровых сценариев, а не само S3.

`DATABASE_URL` приходит из окружения CI; без него весь модуль пропускается
(локально без PostgreSQL интеграционные тесты не выполняются).
"""

import io
import os

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from backend import store as store_mod
from backend.migrate import migrate

DATABASE_URL = os.environ.get("DATABASE_URL")

pytestmark = pytest.mark.skipif(
    DATABASE_URL is None,
    reason="DATABASE_URL не задан: интеграционные тесты требуют PostgreSQL",
)

SERVICE_TOKEN = "local-internal-change-me"


class FakeS3:
    """Хранилище в памяти: upload кладёт файл, claim читает тот же файл."""

    def __init__(self):
        self.objects = {}

    def create_bucket(self, Bucket):
        return {}

    def head_bucket(self, Bucket):
        return {}

    def put_object(self, Bucket, Key, Body, ContentType):
        self.objects[Key] = Body
        return {}

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[Key])}


@pytest.fixture(scope="session")
def db():
    """Схема + сид синтетической компании, один раз на сессию."""
    migrate()
    store_mod.seed()
    return DATABASE_URL


@pytest.fixture()
def client(monkeypatch, db):
    # Один экземпляр заглушки на весь тест: `s3()` вызывается и при upload,
    # и при claim — новая заглушка на каждый вызов потеряла бы файл между ними.
    fake = FakeS3()
    monkeypatch.setattr(store_mod, "s3", lambda: fake)
    # TestClient без контекстного менеджера не запускает lifespan:
    # migrate/seed уже выполнены в фикстуре `db`, а S3 заглушена.
    return TestClient(store_mod.app)


def _user(role):
    with psycopg.connect(DATABASE_URL, row_factory=dict_row) as conn:
        return conn.execute(
            "SELECT id, company_id FROM app_user WHERE role=%s AND is_active LIMIT 1",
            (role,),
        ).fetchone()


@pytest.fixture()
def employee(db):
    return _user("employee")


@pytest.fixture()
def accountant(db):
    return _user("accountant")


def headers(user):
    """Служебный токен + идентификатор пользователя, как ставит public API."""
    return {"X-Service-Token": SERVICE_TOKEN, "X-User-ID": str(user["id"])}


@pytest.fixture()
def categories(db):
    with psycopg.connect(DATABASE_URL, row_factory=dict_row) as conn:
        return {
            r["code"]: r
            for r in conn.execute(
                "SELECT id, code, name, is_reimbursable FROM expense_category ORDER BY id"
            ).fetchall()
        }
