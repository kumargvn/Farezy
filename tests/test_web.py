"""The web page has its own copy of the search. It must match the Python tools."""

import json
import random
import shutil
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

from farezy import tools
from farezy.models import CheapestDates, FareSearch
from farezy.seed import seed

WEB = Path(__file__).parent.parent / "web"
sys.path.insert(0, str(WEB))
from build import build, site_data  # noqa: E402

RUN_JS = """
import { readFileSync } from "node:fs";
const { createSearch } = await import(process.argv[1]);
const { data, now, fares, dates } = JSON.parse(readFileSync(0));
const search = createSearch(data);
console.log(JSON.stringify({
  fares: fares.map((q) => search.searchFares(q, now)),
  dates: dates.map((q) => search.cheapestDates(q, now)),
}));
"""


def flight(leg):
    return leg and [leg.origin, leg.destination, f"{leg.departs:%Y-%m-%dT%H:%M}",
                    f"{leg.arrives:%Y-%m-%dT%H:%M}", leg.flight_number, int(leg.price)]


def js_flight(leg):
    return leg and [leg["origin"], leg["destination"], leg["departs"], leg["arrives"], leg["number"], leg["price"]]


def option(o):
    return o and [o.itinerary_id, flight(o.outbound), flight(o.inbound), int(o.total_price), int(o.saving), o.trade_offs]


def js_option(o):
    return o and [o["id"], js_flight(o["outbound"]), js_flight(o["inbound"]), o["totalPrice"], o["saving"], o["tradeOffs"]]


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_page_search_matches_python(conn):
    today = date.today()
    seed(conn, today)
    now = conn.execute("SELECT now() AS now").fetchone()["now"]
    rng = random.Random(7)
    cities = [r["city"] for r in conn.execute("SELECT DISTINCT city FROM airports ORDER BY city").fetchall()]

    fares, dates = [], []
    for _ in range(150):
        origin, destination = rng.sample(cities, 2)
        leave = today + timedelta(days=rng.randrange(345))
        back = leave + timedelta(days=rng.randrange(15)) if rng.random() < 0.6 else None
        fares.append(FareSearch(
            origin=origin, destination=destination, depart_date=leave, return_date=back,
            flex_days=rng.choice([0, 1, 3, 7]), max_stops=rng.choice([None, None, 0]),
            include_nearby=rng.random() < 0.5, passengers=rng.randint(1, 9)))
        dates.append(CheapestDates(
            origin=origin, destination=destination, month=f"{leave:%Y-%m}",
            trip_nights=rng.choice([None, 1, 7]), max_stops=rng.choice([None, 0])))

    result = subprocess.run(
        ["node", "--input-type=module", "-e", RUN_JS, (WEB / "search.js").as_uri()],
        input=json.dumps({
            "data": site_data(today), "now": now.timestamp() * 1000,
            "fares": [{
                "origin": q.origin, "destination": q.destination, "departDate": str(q.depart_date),
                "returnDate": q.return_date and str(q.return_date), "flexDays": q.flex_days,
                "maxStops": q.max_stops, "includeNearby": q.include_nearby, "passengers": q.passengers,
            } for q in fares],
            "dates": [{"origin": q.origin, "destination": q.destination, "month": q.month,
                       "tripNights": q.trip_nights, "maxStops": q.max_stops} for q in dates],
        }),
        capture_output=True, text=True, check=True)
    page = json.loads(result.stdout)

    matched = 0
    for q, js in zip(fares, page["fares"], strict=True):
        py = tools.search_fares(conn, q)
        matched += bool(py.options)
        assert [js_option(o) for o in js["options"]] == [option(o) for o in py.options], q
        assert js_option(js["exact"]) == option(py.exact_match), q
        assert js_option(js["fastest"]) == option(py.fastest), q
        assert js["closestDates"] == [str(d) for d in py.closest_dates], q
    for q, js in zip(dates, page["dates"], strict=True):
        py = tools.cheapest_dates(conn, q)
        assert [(d["departDate"], d["returnDate"], d["pricePerPerson"]) for d in js["dates"]] == [
            (str(d.depart_date), d.return_date and str(d.return_date), int(d.price_per_person)) for d in py.dates], q
        assert js["typicalPrice"] == (py.typical_price and int(py.typical_price)), q
    assert matched > 40


@pytest.mark.parametrize("api,shown", [("", ""), (".", "."), ("https://chat.example/", "https://chat.example")])
def test_page_knows_where_the_chat_server_is(tmp_path, api, shown):
    build(tmp_path / "out", api)
    assert f'<meta name="farezy-api" content="{shown}">' in (tmp_path / "out" / "index.html").read_text()
