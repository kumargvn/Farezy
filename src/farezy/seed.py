"""Create the tables and fill them with sample airports, fares and FAQs.

Edit the CSV files in data/ to change routes, prices or FAQ text, then run again.
Fares are generated for both directions of each route. The same date always gets
the same price, so results are repeatable.
"""

import csv
import zlib
from datetime import date, datetime, time, timedelta
from importlib.resources import files
from zoneinfo import ZoneInfo

import psycopg

CURRENCY = "INR"
DAYS = 330

FARE_COLUMNS = (
    "id", "origin", "destination", "depart_date", "depart_at", "duration_minutes",
    "airline", "flight_number", "stops", "price", "currency", "cabin_bag_kg",
    "checked_bag_kg", "checked_bag_fee", "change_fee", "refundable", "is_sample",
)


def read_csv(name: str) -> list[dict]:
    text = files("farezy").joinpath("data", name).read_text(encoding="utf-8")
    return list(csv.DictReader(text.splitlines()))


def _spread(key: str, size: int) -> int:
    """A repeatable number from 0 to size - 1 for this key."""
    return zlib.crc32(key.encode()) % size


def sample_price(base: float, factor: float, day: date, key: str) -> int:
    weekday = {1: 0.90, 2: 0.90, 4: 1.12, 5: 1.08, 6: 1.12}.get(day.weekday(), 1.0)
    holiday = (day.month, day.day) >= (12, 15) or (day.month, day.day) <= (1, 5)
    season = 1.30 if holiday else 1.15 if day.month in (5, 6) else 1.0
    noise = 0.90 + _spread(f"{key}{day}", 21) / 100
    return round(base * factor * weekday * season * noise / 50) * 50


def sample_fares(start: date, days: int = DAYS):
    airlines = {a["code"]: a for a in read_csv("airlines.csv")}
    zones = {a["iata"]: ZoneInfo(a["timezone"]) for a in read_csv("airports.csv")}
    for route in read_csv("routes.csv"):
        there = (route["origin"], route["destination"])
        for origin, destination in (there, there[::-1]):
            for code in route["airlines"].split("|"):
                airline = airlines[code]
                key = f"{origin}{destination}{code}"
                flight = f"{code}{100 + _spread(key, 900)}"
                leaves = time(5 + _spread(key + "h", 18), 5 * _spread(key + "m", 12))
                for offset in range(days):
                    day = start + timedelta(days=offset)
                    yield (
                        f"{origin}{destination}-{day:%Y%m%d}-{flight}",
                        origin, destination, day,
                        datetime.combine(day, leaves, zones[origin]),
                        int(route["flight_minutes"]) + int(airline["extra_minutes"]),
                        airline["name"], flight, int(airline["stops"]),
                        sample_price(float(route["base_price"]), float(airline["price_factor"]), day, key),
                        CURRENCY, int(airline["cabin_bag_kg"]), int(airline["checked_bag_kg"]),
                        airline["checked_bag_fee"] or None, airline["change_fee"] or None,
                        airline["refundable"] == "yes", True,
                    )


def create_tables(conn: psycopg.Connection) -> None:
    conn.execute(files("farezy").joinpath("schema.sql").read_text(encoding="utf-8"))


def load_airports_and_faq(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO airports VALUES (%(iata)s, %(name)s, %(city)s, %(country)s,
                   %(latitude)s, %(longitude)s, %(timezone)s, %(aliases)s)
               ON CONFLICT (iata) DO UPDATE SET name = excluded.name, city = excluded.city,
                   country = excluded.country, latitude = excluded.latitude,
                   longitude = excluded.longitude, timezone = excluded.timezone,
                   aliases = excluded.aliases""",
            [a | {"aliases": [x for x in a["aliases"].split("|") if x]} for a in read_csv("airports.csv")],
        )
        cur.execute("DELETE FROM faq WHERE is_sample")
        cur.executemany(
            """INSERT INTO faq (id, topic, question, keywords, answer, is_sample)
               VALUES (%(id)s, %(topic)s, %(question)s, %(keywords)s, %(answer)s, true)""",
            read_csv("faq.csv"),
        )


def seed_if_needed(conn: psycopg.Connection) -> int:
    """Create the tables, and load the sample fares if there are none or they are over a month old."""
    create_tables(conn)
    last = conn.execute("SELECT max(depart_date) AS day FROM fares WHERE is_sample").fetchone()["day"]
    if last and last >= date.today() + timedelta(days=DAYS - 31):
        return 0
    return seed(conn)


def seed(conn: psycopg.Connection, start: date | None = None, days: int = DAYS) -> int:
    """Replace the sample data and return the number of fares. Booking requests are kept."""
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("SET LOCAL statement_timeout = '60s'")
        create_tables(conn)
        load_airports_and_faq(conn)
        cur.execute("DELETE FROM fares WHERE is_sample")
        count = 0
        with cur.copy(f"COPY fares ({', '.join(FARE_COLUMNS)}) FROM STDIN") as copy:
            for row in sample_fares(start or date.today(), days):
                copy.write_row(row)
                count += 1
    conn.execute("ANALYZE fares")
    return count
