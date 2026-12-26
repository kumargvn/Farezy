"""Duffel is replaced by made-up answers here, except in the test marked live."""

import json
import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import httpx
import pytest

from farezy import duffel, tools
from farezy.agent import Agent
from farezy.models import BookingRequest, CheapestDates, FareSearch

DAY = date.today() + timedelta(days=40)
ZONES = {"HYD": "Asia/Kolkata", "DXB": "Asia/Dubai", "SHJ": "Asia/Dubai", "DEL": "Asia/Kolkata", "VGA": "Asia/Kolkata", "AUH": "Asia/Dubai"}
ALLOWED = {"allowed": True, "penalty_amount": "20.00", "penalty_currency": "USD"}


def airport(code):
    return {"iata_code": code, "name": code, "city_name": f"City {code}", "time_zone": ZONES[code]}


def leg(origin, destination, day, airline="Real Air", via=None, bags=1, operator=None, leaves="10:00"):
    points = [origin, *([via] if via else []), destination]
    segments = []
    for n, (a, b) in enumerate(zip(points, points[1:])):
        segments.append({
            "origin": airport(a), "destination": airport(b), "stops": [],
            "departing_at": f"{day}T{leaves if not n else '15:00'}:00",
            "arriving_at": f"{day}T{'12:30' if n == len(points) - 2 and not via else '14:00' if not n else '18:00'}:00",
            "marketing_carrier": {"name": airline, "iata_code": "RA"}, "marketing_carrier_flight_number": f"10{n}",
            "operating_carrier": {"name": operator or airline},
            "passengers": [{"baggages": [{"type": "checked", "quantity": bags}, {"type": "carry_on", "quantity": 1}]}],
        })
    return {"segments": segments}


def offer(amount, *legs, passengers=1, change=ALLOWED, refund=ALLOWED, **changes):
    return {
        "id": f"off_{amount.replace('.', '')}", "live_mode": False, "total_amount": amount, "total_currency": "USD",
        "expires_at": (datetime.now(UTC) + timedelta(minutes=30)).isoformat(),
        "passengers": [{}] * passengers, "slices": list(legs),
        "conditions": {"change_before_departure": change, "refund_before_departure": refund},
    } | changes


@pytest.fixture
def supplier(monkeypatch):
    """Answers searches with supplier.offers(slices) and records each one."""
    class Supplier:
        rate = 90
        searches = []
        status = 201

        @staticmethod
        def offers(slices):
            return [offer("100.00", *(leg(s["origin"], s["destination"], s["departure_date"]) for s in slices))]

        def request(self, method, url, **kwargs):
            if method == "GET":
                found = self.single
                return httpx.Response(200 if found else 404, json={"data": found} if found else {"errors": [{}]})
            data = kwargs["json"]["data"]
            self.searches.append(data)
            assert kwargs["headers"]["Authorization"] == "Bearer duffel_test_x"
            if self.status != 201:
                return httpx.Response(self.status, json={"errors": [{"code": "rate_limit_exceeded"}]})
            return httpx.Response(201, json={"data": {"offers": self.offers(data["slices"])}})

        def get(self, url, **kwargs):
            assert url.endswith("/usd/inr")
            if not self.rate:
                raise httpx.ConnectError("blocked")
            return httpx.Response(200, json={"rate": self.rate}, request=httpx.Request("GET", url))

    fake = Supplier()
    fake.searches = []
    monkeypatch.setenv("DUFFEL_TOKEN", "duffel_test_x")
    monkeypatch.setattr(duffel, "_rates", {})
    monkeypatch.setattr(httpx, "request", fake.request)
    monkeypatch.setattr(httpx, "get", fake.get)
    return fake


def search(conn, **changes):
    return tools.search_fares(conn, FareSearch(
        **{"origin": "Hyderabad", "destination": "DXB", "depart_date": DAY} | changes))


def test_converts_and_labels_an_offer(conn, supplier):
    supplier.offers = lambda s: [offer("100.00", leg("HYD", "DXB", DAY, operator="Partner Air", bags=0), change=None)]
    result = search(conn)
    option = result.options[0]
    assert (option.total_price, option.currency, option.converted_from) == (9000, "INR", "USD 100.00")
    assert option.is_sample and "not real" in result.notice
    assert (option.outbound.duration_minutes, option.outbound.stops) == (240, 0)  # 10:00 to 12:30, 1.5 hours apart
    assert option.outbound.changes_allowed is None and option.outbound.refundable
    assert option.trade_offs == [
        "Outbound: no checked bag included", "Outbound: operated by Partner Air",
        "Changes: the airline's rule was not given, so a human agent must check it",
        "Refunds: allowed, for a fee of about INR 1800",
    ]
    assert result.coverage is None


def test_total_covers_every_passenger(conn, supplier):
    supplier.offers = lambda s: [offer("300.00", leg("HYD", "DXB", DAY), passengers=3)]
    option = search(conn, passengers=3).options[0]
    assert len(supplier.searches[0]["passengers"]) == 3
    assert (option.price_per_person, option.total_price) == (9000, 27000)


def test_without_a_rate_the_price_stays_in_dollars(conn, supplier):
    supplier.rate = None
    option = search(conn).options[0]
    assert (option.total_price, option.currency, option.converted_from) == (Decimal("100.00"), "USD", None)


def test_picks_different_airlines_and_the_fastest(conn, supplier):
    supplier.offers = lambda s: [
        offer("90.00", leg("HYD", "DXB", DAY, "A", via="DEL")), offer("95.00", leg("HYD", "DXB", DAY, "A", via="DEL")),
        offer("120.00", leg("HYD", "DXB", DAY, "B")), offer("130.00", leg("HYD", "DXB", DAY, "C", via="DEL")),
        offer("140.00", leg("HYD", "DXB", DAY, "D", via="DEL")),
    ]
    result = search(conn)
    assert [o.outbound.airline for o in result.options] == ["A", "B", "C"]
    assert result.fastest.outbound.airline == "B" and result.options[0].outbound.stops == 1
    assert [o.outbound.airline for o in search(conn, max_stops=0).options] == ["B"]
    assert supplier.searches[-1]["max_connections"] == 0


def test_round_trip(conn, supplier):
    back = DAY + timedelta(days=7)
    option = search(conn, return_date=back, flex_days=1).options[0]
    assert option.inbound.origin == "DXB" and option.total_price == 9000 and option.outbound.price is None
    assert {(s["slices"][0]["departure_date"], s["slices"][1]["departure_date"]) for s in supplier.searches} == {
        (str(DAY + timedelta(days=n)), str(back + timedelta(days=n))) for n in (-1, 0, 1)}


def test_wide_search_is_limited_and_says_so(conn, supplier):
    def offers(slices):
        s = slices[0]
        price = "60.00" if s["destination"] == "SHJ" else "100.00"
        return [offer(price, leg(s["origin"], s["destination"], s["departure_date"]))]
    supplier.offers = offers
    supplier_dates = search(conn, flex_days=7, include_nearby=True)
    assert len(supplier.searches) == duffel.MAX_SEARCHES
    searched = [(s["slices"][0]["destination"], s["slices"][0]["departure_date"]) for s in supplier.searches]
    assert ("DXB", str(DAY)) in searched and ("SHJ", str(DAY)) in searched
    assert supplier_dates.coverage.startswith("Only 8 of ")
    best = supplier_dates.options[0]
    assert best.outbound.destination == "SHJ" and best.saving == 3600
    assert "km from the airport asked for" in best.trade_offs[0]
    assert supplier_dates.exact_match.outbound.destination == "DXB"


def test_month_search_spreads_over_the_month(conn, supplier):
    month = (DAY.replace(day=1) + timedelta(days=32)).replace(day=1)
    result = tools.cheapest_dates(conn, CheapestDates(origin="HYD", destination="DXB", month=f"{month:%Y-%m}"))
    days = sorted(s["slices"][0]["departure_date"] for s in supplier.searches)
    assert len(set(days)) == duffel.MAX_SEARCHES and days[0] == str(month) and int(days[-1][-2:]) >= 28
    assert len(result.dates) == 5 and "Other days may be cheaper" in result.coverage and "not real" in result.notice


@pytest.mark.parametrize("problem", ["limit", "live token", "live offer"])
def test_refuses_live_mode_and_explains_failures(conn, supplier, monkeypatch, problem):
    if problem == "limit":
        supplier.status = 429
    elif problem == "live token":
        monkeypatch.setenv("DUFFEL_TOKEN", "duffel_live_x")
    else:
        supplier.offers = lambda s: [offer("100.00", leg("HYD", "DXB", DAY), live_mode=True)]
    with pytest.raises(tools.ToolError) as error:
        search(conn)
    assert error.value.code == "fare_search_unavailable"


def request(**changes):
    return BookingRequest(
        **{"name": "Asha", "contact": "asha@example.com", "itinerary_id": "off_10000"} | changes)


def test_booking_request_checks_the_offer_again(conn, supplier):
    supplier.single = offer("100.00", leg("HYD", "DXB", DAY))
    receipt = tools.create_booking_request(conn, request(), quoted=Decimal(9000))
    assert receipt.itinerary.total_price == 9000 and "not real" in receipt.notice and not receipt.confirmed
    with pytest.raises(tools.ToolError, match="Search again for 2"):
        tools.create_booking_request(conn, request(passengers=2))
    supplier.single = offer("100.00", leg("HYD", "DXB", DAY), expires_at="2020-01-01T00:00:00Z")
    with pytest.raises(tools.ToolError, match="no longer available"):
        tools.create_booking_request(conn, request())
    supplier.single = None
    with pytest.raises(tools.ToolError, match="no longer available"):
        tools.create_booking_request(conn, request())


def test_a_higher_price_needs_a_new_yes(conn, supplier):
    def call(tool, **args):
        return {"role": "model", "text": "", "calls": [{"id": "1", "name": tool, "args": args}]}

    def say(text):
        return {"role": "model", "text": text, "calls": []}

    booking = request().model_dump(mode="json")
    answers = iter([
        call("search_fares", origin="HYD", destination="DXB", depart_date=str(DAY)), say("INR 9,000"),
        call("create_booking_request", **booking), call("create_booking_request", **booking), say("Now INR 9,900. Agree?"),
        call("create_booking_request", **booking), say("Sent"),
    ])

    class Model:
        def generate(self, *args):
            return next(answers)

    def saved():
        return conn.execute("SELECT total_price FROM booking_requests").fetchall()

    agent = Agent(conn, Model())
    agent.reply("Hyderabad to Dubai. I am Asha, asha@example.com")
    supplier.single = offer("110.00", leg("HYD", "DXB", DAY), id="off_10000")
    assert agent.reply("Yes, the first one").text.startswith("Now INR 9,900") and not saved()
    assert agent.reply("Yes").booking and saved() == [{"total_price": 9900}]


@pytest.mark.live
def test_real_duffel_test_mode(conn):
    if not os.environ.get("DUFFEL_TOKEN"):
        pytest.skip("needs DUFFEL_TOKEN")
    result = search(conn, return_date=DAY + timedelta(days=7), passengers=2, include_nearby=True)
    print(json.dumps(result.model_dump(mode="json"), indent=1))
    option = result.options[0]
    assert option.is_sample and option.inbound
    current, passengers = duffel.get_option(option.itinerary_id)
    assert passengers == 2 and current.total_price > 0
