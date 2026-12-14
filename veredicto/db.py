"""Database access helpers shared by the tools."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import psycopg
from psycopg.rows import dict_row

from veredicto.config import DATABASE_URL


def get_connection() -> psycopg.Connection:
    """Open a new connection whose rows come back as dicts."""
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)


@contextmanager
def use_connection(conn: psycopg.Connection | None = None) -> Iterator[psycopg.Connection]:
    """Reuse the caller's connection, or open one that commits and closes on exit.

    Tests pass their own connection so they can roll everything back afterwards.
    """
    if conn is not None:
        yield conn
        return
    with get_connection() as new_conn:
        yield new_conn


def to_jsonable(value: Any) -> Any:
    """Convert database values (dates, Decimals) into plain JSON types for the model."""
    if isinstance(value, dict):
        return {key: to_jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [to_jsonable(item) for item in value]
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value
