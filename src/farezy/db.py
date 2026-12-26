"""Database connection settings."""

import os

import psycopg
from psycopg.rows import dict_row


def connect(url: str | None = None) -> psycopg.Connection:
    """Connect using DATABASE_URL. Queries stop after 3 seconds, since a caller is waiting."""
    url = url or os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("Set DATABASE_URL, for example postgresql://farezy:farezy@localhost/farezy")
    conn = psycopg.connect(url, row_factory=dict_row, autocommit=True, connect_timeout=5)
    conn.execute("SET statement_timeout = '3s'")
    return conn
