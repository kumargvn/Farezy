"""Live fare search with Duffel, used instead of the sample fares when DUFFEL_TOKEN is set.

Only Duffel's test mode is supported. It returns real airline names with prices that are not real,
so every option is marked as a sample. Fares are not saved for later searches, because Duffel's
terms do not clearly allow it.
"""

import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import NamedTuple
from zoneinfo import ZoneInfo

import httpx

from .models import Flight, Option

log = logging.getLogger(__name__)

URL = "https://api.duffel.com/air/"
MAX_SEARCHES = 8  # for one question. Duffel allows 30 a minute in test mode.
SUPPLIER_TIMEOUT = 15  # seconds that Duffel waits for airlines
CURRENCY = "INR"  # shown to travelers. Duffel answers in the currency of the account.
RATE_URL = "https://api.frankfurter.dev/v2/rate/{}/{}"  # free, from central banks, no key
RATE_HOURS = 12

_parsing = threading.Lock()  # one answer can be 5 MB of JSON, and small servers have little memory
_rates: dict[str, tuple[float, Decimal | None]] = {}


class SupplierError(Exception):
    """Duffel could not answer. The details are in the log."""


class Trip(NamedTuple):
    origin: str
    destination: str
    depart_date: date
    return_date: date | None


def enabled() -> bool:
    return bool(os.environ.get("DUFFEL_TOKEN"))


def _request(method: str, path: str, **kwargs) -> httpx.Response:
    token = os.environ["DUFFEL_TOKEN"].strip()
    if not token.startswith("duffel_test_"):
        log.error("DUFFEL_TOKEN is not a test token. Live fares are not supported yet")
        raise SupplierError
    try:
        return httpx.request(
            method, URL + path, timeout=SUPPLIER_TIMEOUT + 10,
            headers={"Authorization": f"Bearer {token}", "Duffel-Version": "v2", "Accept": "application/json"},
            **kwargs,
        )
    except httpx.HTTPError as error:
        log.warning("Duffel cannot be reached: %s", type(error).__name__)
        raise SupplierError from error


def _check(response: httpx.Response) -> None:
    if response.is_error:
        try:
            problem = response.json()["errors"][0]
            detail = f"{problem.get('code')}: {problem.get('message')}"
        except (ValueError, LookupError, TypeError, AttributeError):
            detail = "no details"
        log.warning("Duffel answered %s, %s", response.status_code, detail)
        raise SupplierError


# --- Currency -------------------------------------------------------------------

def _rate(currency: str) -> Decimal | None:
    """Rupees for one unit of this currency, or None if the rate is not available."""
    if currency == CURRENCY:
        return Decimal(1)
    until, rate = _rates.get(currency, (0, None))
    if time.monotonic() < until:
        return rate
    try:
        response = httpx.get(RATE_URL.format(currency.lower(), CURRENCY.lower()), timeout=5)
        response.raise_for_status()
        rate = Decimal(str(response.json()["rate"]))
        if not (rate.is_finite() and rate > 0):
            raise ValueError("not a usable rate")
        hours = RATE_HOURS
    except (httpx.HTTPError, ValueError, ArithmeticError, LookupError, TypeError) as error:
        log.warning("No %s to %s rate: %s", currency, CURRENCY, type(error).__name__)
        hours = 0.1  # keep an older rate for a few minutes, then ask again
    _rates[currency] = (time.monotonic() + hours * 3600, rate)
    return rate


# --- Reading an offer -------------------------------------------------------------

def _airlines(segments: list[dict], role: str) -> list[str]:
    return list(dict.fromkeys(s[role]["name"] for s in segments))


def _bags(segments: list[dict], kind: str) -> int:
    """Bags included on every flight of the journey."""
    return min(
        sum(b["quantity"] for b in p["baggages"] if b["type"] == kind) for s in segments for p in s["passengers"])


def _flight(leg: dict, price: Decimal, conditions: dict) -> Flight:
    segments = leg["segments"]
    first, last = segments[0], segments[-1]
    departs = datetime.fromisoformat(first["departing_at"])
    arrives = datetime.fromisoformat(last["arriving_at"])
    length = (arrives.replace(tzinfo=ZoneInfo(last["destination"]["time_zone"]))
              - departs.replace(tzinfo=ZoneInfo(first["origin"]["time_zone"])).astimezone(UTC))
    change, refund = conditions.get("change_before_departure"), conditions.get("refund_before_departure")
    return Flight(
        origin=first["origin"]["iata_code"],
        origin_city=first["origin"]["city_name"] or first["origin"]["name"],
        destination=last["destination"]["iata_code"],
        destination_city=last["destination"]["city_name"] or last["destination"]["name"],
        departs=departs, arrives=arrives, duration_minutes=int(length.total_seconds() // 60),
        stops=len(segments) - 1 + sum(len(s["stops"]) for s in segments),
        airline=" and ".join(_airlines(segments, "marketing_carrier")),
        flight_number=", ".join(
            f"{s['marketing_carrier']['iata_code']}{s['marketing_carrier_flight_number']}" for s in segments),
        price=price, cabin_bag_kg=None, checked_bag_kg=None, checked_bags=_bags(segments, "checked"),
        checked_bag_fee=None, change_fee=None,
        changes_allowed=change and change["allowed"], refundable=refund and refund["allowed"],
    )


def _to_option(offer: dict) -> Option:
    if offer["live_mode"]:
        log.error("Duffel returned a live offer. Live fares are not supported yet")
        raise SupplierError
    passengers = len(offer["passengers"])
    amount, currency = Decimal(offer["total_amount"]), offer["total_currency"]
    rate = _rate(currency)
    shown = CURRENCY if rate else currency
    each = round(amount * rate / passengers) if rate else round(amount / passengers, 2)
    conditions = offer["conditions"] or {}
    # Duffel prices the whole trip, so a round trip has no price for each direction.
    legs = [_flight(leg, each if len(offer["slices"]) == 1 else None, conditions) for leg in offer["slices"]]

    notes = []
    for label, leg in zip(("Outbound", "Return"), offer["slices"]):
        others = [a for a in _airlines(leg["segments"], "operating_carrier")
                  if a not in _airlines(leg["segments"], "marketing_carrier")]
        if others:
            notes.append(f"{label}: operated by {' and '.join(others)}")
    for label, key in (("Changes", "change_before_departure"), ("Refunds", "refund_before_departure")):
        rule = conditions.get(key)
        if not rule:
            notes.append(f"{label}: the airline's rule was not given, so a human agent must check it")
        elif rule["allowed"] and rule["penalty_amount"] is None:
            notes.append(f"{label}: allowed, but the airline's fee was not given")
        elif rule["allowed"] and (fee := Decimal(rule["penalty_amount"])):
            fee_rate = _rate(rule["penalty_currency"])
            listed = f"{CURRENCY} {round(fee * fee_rate)}" if fee_rate else f"{rule['penalty_currency']} {fee}"
            notes.append(f"{label}: allowed, for a fee of about {listed}")
    return Option(
        itinerary_id=offer["id"], outbound=legs[0], inbound=legs[1] if len(legs) == 2 else None,
        price_per_person=each, total_price=each * passengers, currency=shown, is_sample=True,
        converted_from=f"{currency} {amount}" if shown != currency else None, trade_offs=notes,
    )


# --- Searching --------------------------------------------------------------------

def by_price(option: Option) -> tuple:
    return option.total_price, minutes(option), option.itinerary_id


def by_time(option: Option) -> tuple:
    return minutes(option), option.total_price, option.itinerary_id


def minutes(option: Option) -> int:
    return option.outbound.duration_minutes + (option.inbound.duration_minutes if option.inbound else 0)


def best_of_each(options: list[Option]) -> list[Option]:
    """The cheapest option for each set of airports and airlines, cheapest first."""
    best: dict[tuple, Option] = {}
    for option in sorted(options, key=by_price):
        kind = tuple((leg.origin, leg.destination, leg.airline) for leg in (option.outbound, option.inbound) if leg)
        best.setdefault(kind, option)
    return list(best.values())


def _search(trip: Trip, passengers: int, max_stops: int | None) -> list[Option]:
    """One search: the cheapest option of each airline, and the fastest."""
    slices = [{"origin": trip.origin, "destination": trip.destination, "departure_date": str(trip.depart_date)}]
    if trip.return_date:
        slices.append(
            {"origin": trip.destination, "destination": trip.origin, "departure_date": str(trip.return_date)})
    response = _request(
        "POST", "offer_requests",
        params={"return_offers": "true", "supplier_timeout": SUPPLIER_TIMEOUT * 1000},
        json={"data": {
            "slices": slices, "passengers": [{"type": "adult"}] * passengers, "cabin_class": "economy",
            "max_connections": 1 if max_stops is None else min(max_stops, 2),
        }},
    )
    _check(response)
    now = datetime.now(UTC)
    with _parsing:
        offers = json.loads(response.content)["data"]["offers"]
        options = [_to_option(offer) for offer in offers if _leaves(offer) > now]
    if max_stops is not None:  # a flight can also stop without a change of plane
        options = [o for o in options if all(leg.stops <= max_stops for leg in (o.outbound, o.inbound) if leg)]
    return [*best_of_each(options), min(options, key=by_time)] if options else []


def _leaves(offer: dict) -> datetime:
    first = offer["slices"][0]["segments"][0]
    return datetime.fromisoformat(first["departing_at"]).replace(tzinfo=ZoneInfo(first["origin"]["time_zone"]))


def search(trips: list[Trip], passengers: int = 1, max_stops: int | None = None) -> dict[Trip, list[Option]]:
    """Search up to MAX_SEARCHES trips at the same time. Trips whose search failed are left out."""
    if not trips:
        return {}

    def attempt(trip: Trip) -> list[Option] | None:
        try:
            return _search(trip, passengers, max_stops)
        except SupplierError:
            return None

    with ThreadPoolExecutor(MAX_SEARCHES) as pool:
        found = dict(zip(trips, pool.map(attempt, trips[:MAX_SEARCHES])))
    found = {trip: options for trip, options in found.items() if options is not None}
    if not found:
        raise SupplierError
    return found


def get_option(offer_id: str) -> tuple[Option, int] | None:
    """An option at its current price and its number of passengers, or None if it has expired."""
    response = _request("GET", f"offers/{offer_id}")
    if response.status_code in (404, 410, 422):
        return None
    _check(response)
    offer = response.json()["data"]
    if datetime.fromisoformat(offer["expires_at"]) <= datetime.now(UTC):
        return None
    return _to_option(offer), len(offer["passengers"])
