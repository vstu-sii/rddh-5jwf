"""Транзакционный SQL-раннер, включая обновление существующей базы лабы 2."""

import os
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[1]


def migrate() -> None:
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(531003)")
        try:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migration "
                "(version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
            )
            for path in sorted((ROOT / "migrations").glob("*.sql")):
                if conn.execute(
                    "SELECT 1 FROM schema_migration WHERE version=%s", (path.name,)
                ).fetchone():
                    continue
                baseline_exists = (
                    path.name.startswith("0001")
                    and conn.execute("SELECT to_regclass('public.company')").fetchone()[0]
                )
                with conn.transaction():
                    if not baseline_exists:
                        # Files contain no BEGIN/COMMIT: schema + version are one transaction.
                        conn.execute(path.read_text(encoding="utf-8"))
                    conn.execute("INSERT INTO schema_migration(version) VALUES (%s)", (path.name,))
        finally:
            conn.execute("SELECT pg_advisory_unlock(531003)")


if __name__ == "__main__":
    migrate()
