"""Each run uses its own temporary schema, so tests never touch existing tables."""

import secrets
from datetime import date

import pytest
from dotenv import find_dotenv, load_dotenv

from farezy.db import connect
from farezy.seed import FARE_COLUMNS, create_tables, load_airports_and_faq

load_dotenv(find_dotenv(usecwd=True))


@pytest.fixture(autouse=True)
def sample_fares(request, monkeypatch):
    """Use the sample fares, even on a computer whose .env has a Duffel token."""
    if "live" not in request.keywords or request.module.__name__ == "test_live":
        monkeypatch.delenv("DUFFEL_TOKEN", raising=False)


@pytest.fixture(scope="session")
def database():
    schema = f"test_{secrets.token_hex(6)}"
    with connect() as conn:
        conn.execute(f"CREATE SCHEMA {schema}")
        try:
            conn.execute(f"SET search_path TO {schema}")
            create_tables(conn)
            load_airports_and_faq(conn)
            yield conn
        finally:
            conn.execute(f"DROP SCHEMA {schema} CASCADE")


@pytest.fixture
def conn(database):
    """Undo whatever the test wrote."""
    with database.transaction(force_rollback=True):
        yield database


@pytest.fixture
def add_fare(conn):
    def add(origin, destination, day, price, **changes):
        n = conn.execute("SELECT count(*) AS n FROM fares").fetchone()["n"]
        fare = dict(
            id=f"T{n}", origin=origin, destination=destination, depart_date=date.fromisoformat(day),
            depart_at=f"{day} 06:00+00", duration_minutes=240, airline="Test Air", flight_number=f"T{n}",
            stops=0, price=price, currency="INR", cabin_bag_kg=7, checked_bag_kg=15, checked_bag_fee=None,
            change_fee=0, refundable=True, is_sample=True,
        ) | changes
        conn.execute(
            f"INSERT INTO fares ({', '.join(FARE_COLUMNS)}) VALUES ({', '.join(['%s'] * len(FARE_COLUMNS))})",
            [fare[c] for c in FARE_COLUMNS],
        )
        return fare["id"]
    return add
