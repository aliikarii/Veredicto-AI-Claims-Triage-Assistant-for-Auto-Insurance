"""Database access: a single helper that opens a psycopg connection."""

import psycopg
from psycopg.rows import dict_row

from veredicto.config import DATABASE_URL


def get_connection() -> psycopg.Connection:
    """Open a new connection whose rows come back as dicts."""
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)
