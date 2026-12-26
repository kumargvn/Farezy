"""Build the public demo page into dist/, with the sample fares as one JSON file.

The fares come from the same generator that fills the database, so both show the same prices.
The chat is shown only if --api says where its server is, and signing in only if there is also a Google client ID.
"""

import argparse
import json
import shutil
from datetime import date
from html import escape
from pathlib import Path

from farezy.accounts import google_client_id
from farezy.models import FARE_NOTICE
from farezy.seed import CURRENCY, DAYS, read_csv, sample_fares

WEB = Path(__file__).parent


def site_data(start: date, days: int = DAYS) -> dict:
    airports = [
        {k: a[k] for k in ("iata", "name", "city", "country", "timezone")}
        | {"latitude": float(a["latitude"]), "longitude": float(a["longitude"])}
        for a in read_csv("airports.csv")
    ]
    flights: dict[tuple, dict] = {}
    for (_, origin, destination, _, departs, minutes, airline, number, stops, price, _,
         cabin, checked, bag_fee, change_fee, refundable, _) in sample_fares(start, days):
        flight = flights.setdefault((origin, destination, number), {
            "origin": origin, "destination": destination, "leaves": f"{departs:%H:%M}",
            "minutes": minutes, "airline": airline, "number": number, "stops": stops,
            "cabinBagKg": cabin, "checkedBagKg": checked,
            "checkedBagFee": bag_fee and int(bag_fee), "changeFee": change_fee and int(change_fee),
            "refundable": refundable, "prices": [],
        })
        flight["prices"].append(price)  # one price a day, starting at `start`
    return {
        "start": start.isoformat(), "days": days, "currency": CURRENCY, "notice": FARE_NOTICE,
        "airports": airports, "flights": list(flights.values()),
        "faq": [{k: f[k] for k in ("question", "answer")} for f in read_csv("faq.csv")],
    }


def build(out: Path, api: str = "", client_id: str | None = None) -> None:
    shutil.rmtree(out, ignore_errors=True)
    shutil.copytree(WEB, out, ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    page = (out / "index.html").read_text(encoding="utf-8")
    for name, value in (("farezy-api", api.rstrip("/")), ("farezy-google", google_client_id() if client_id is None else client_id)):
        page = page.replace(f'name="{name}" content=""', f'name="{name}" content="{escape(value)}"')
    (out / "index.html").write_text(page, encoding="utf-8")
    (out / "fares.json").write_text(json.dumps(site_data(date.today()), separators=(",", ":")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build the web page")
    parser.add_argument("out", nargs="?", type=Path, default=WEB.parent / "dist")
    parser.add_argument("--api", default="", help='address of the chat server, or "." if it also serves this page')
    args = parser.parse_args()
    build(args.out, args.api)
