from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest

from veredicto.db import get_connection

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "db" / "schema.sql"


@pytest.fixture
def db_conn() -> Iterator[psycopg.Connection]:
    """A connection whose changes are rolled back after the test. Skips if Postgres is down."""
    try:
        conn = get_connection()
    except psycopg.OperationalError:
        pytest.skip("PostgreSQL is not reachable; run `docker compose up -d`.")
    try:
        conn.execute(SCHEMA_PATH.read_text())
        yield conn
    finally:
        conn.rollback()
        conn.close()
