"""The tools the agent can call. They are plain functions with no AI in them.

Every price comes from the database. Nothing here confirms or tickets a booking.
"""

import math
import re
import secrets
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal
from difflib import get_close_matches

import psycopg
from psycopg.types.json import Jsonb

from . import duffel
from .models import (
    FARE_NOTICE, TEST_NOTICE, BookingReceipt, BookingRequest, CheapestDates, DatePrice, DateResults,
    FareResults, FareSearch, Flight, Handoff, HandoffReceipt, NearbyAirport, Option, PolicyAnswer,
)

NEARBY_KM = 300
MAX_OPTIONS = 3
# Words found in most travel questions, so they say nothing about the topic.
COMMON_WORDS = "flight flights fly flying ticket tickets fare fares book booking travel trip airline please"


class ToolError(Exception):
    """A problem the agent can explain to the traveler."""

    def __init__(self, code: str, message: str, suggestions: list[str] | None = None):
        super().__init__(message)
        self.code = code
        self.suggestions = suggestions or []
        self.option: Option | None = None  # the option at its new price, if the price changed


# --- Airports -----------------------------------------------------------------

def find_airports(conn: psycopg.Connection, place: str) -> list[dict]:
    """Return the airports for a code, or every airport of a city."""
    airports = conn.execute("SELECT * FROM airports ORDER BY iata").fetchall()
    wanted = place.strip().casefold()
    exact = [a for a in airports if a["iata"].casefold() == wanted]
    if exact:
        return exact
    names: dict[str, list[dict]] = {}
    for a in airports:
        for name in {a["city"], a["name"], *a["aliases"]}:
            names.setdefault(name.casefold(), []).append(a)
    if wanted in names:
        return names[wanted]
    close = [names[n][0]["city"] for n in get_close_matches(wanted, names, n=3, cutoff=0.7)]
    raise ToolError("unknown_place", f"No airport found for '{place}'", list(dict.fromkeys(close)))


def _distance_km(a: dict, b: dict) -> float:
    lat1, lon1, lat2, lon2 = map(
        math.radians, (a["latitude"], a["longitude"], b["latitude"], b["longitude"])
    )
    h = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)
    return 2 * 6371 * math.asin(math.sqrt(h))


def _nearby(conn, asked: list[dict]) -> list[NearbyAirport]:
    codes = [a["iata"] for a in asked]
    others = conn.execute(
        "SELECT * FROM airports WHERE country = %s AND iata <> ALL(%s)", (asked[0]["country"], codes)
    ).fetchall()
    found = [(min(_distance_km(a, o) for a in asked), o) for o in others]
    return [
        NearbyAirport(iata=o["iata"], name=o["name"], city=o["city"], distance_km=round(km))
        for km, o in sorted(found, key=lambda pair: pair[0]) if km <= NEARBY_KM
    ]


def nearby_airports(conn: psycopg.Connection, city: str) -> list[NearbyAirport]:
    """Other airports in the same country within 300 km, nearest first."""
    return _nearby(conn, find_airports(conn, city))


# --- Fares --------------------------------------------------------------------

def _leg_sql(t: str) -> str:
    """One fare as JSON, with local departure and arrival times."""
    return f"""(SELECT to_jsonb({t}) || jsonb_build_object(
        'origin_city', a.city, 'destination_city', b.city,
        'departs', ({t}).depart_at AT TIME ZONE a.timezone,
        'arrives', (({t}).depart_at + ({t}).duration_minutes * interval '1 minute') AT TIME ZONE b.timezone)
        FROM airports a, airports b WHERE a.iata = ({t}).origin AND b.iata = ({t}).destination)"""


ONE_WAY = "fares o"
# The return flies the same airports back, at least 2 hours after landing.
ROUND_TRIP = """fares o JOIN fares r
    ON r.origin = o.destination AND r.destination = o.origin AND r.currency = o.currency
    AND r.depart_at >= o.depart_at + (o.duration_minutes + 120) * interval '1 minute'"""


def _to_option(row: dict, passengers: int) -> Option:
    legs = [leg for leg in (row["o"], row["r"]) if leg]
    each = row["price"]
    for leg in legs:
        leg["changes_allowed"] = leg["change_fee"] is not None
    return Option(
        itinerary_id="_".join(leg["id"] for leg in legs),
        outbound=Flight(**legs[0]),
        inbound=Flight(**legs[1]) if len(legs) == 2 else None,
        price_per_person=each,
        total_price=each * passengers,
        currency=legs[0]["currency"],
        is_sample=any(leg["is_sample"] for leg in legs),
    )


def _find(conn, q: FareSearch, origins, destinations, flex: int, order: str, limit: int) -> list[Option]:
    """Best options, at most one per set of airports and airlines so that each is a real choice."""
    span = timedelta(days=flex)
    where = """o.origin = ANY(%(origins)s) AND o.destination = ANY(%(destinations)s)
        AND o.depart_date BETWEEN %(from)s AND %(to)s AND o.depart_at > now()
        AND (%(stops)s::int IS NULL OR o.stops <= %(stops)s)"""
    args = {
        "origins": origins, "destinations": destinations, "stops": q.max_stops, "limit": limit,
        "from": q.depart_date - span, "to": q.depart_date + span,
    }
    if q.return_date:
        where += """ AND r.depart_date BETWEEN %(rfrom)s AND %(rto)s
            AND (%(stops)s::int IS NULL OR r.stops <= %(stops)s)"""
        args |= {"rfrom": q.return_date - span, "rto": q.return_date + span}
        tables, price, minutes = ROUND_TRIP, "o.price + r.price", "o.duration_minutes + r.duration_minutes"
        inbound, ids = "r", "o.id, r.id"
        kind = "o.origin, o.destination, o.airline, r.airline"
    else:
        tables, price, minutes, inbound, ids = ONE_WAY, "o.price", "o.duration_minutes", "NULL::fares", "o.id"
        kind = "o.origin, o.destination, o.airline"
    first, second = (price, minutes) if order == "price" else (minutes, price)
    rows = conn.execute(
        f"""SELECT {_leg_sql("best.o")} AS o, {_leg_sql("best.r")} AS r, price FROM (
              SELECT DISTINCT ON ({kind}) o, {inbound} AS r, {price} AS price,
                  {first} AS first, {second} AS second, ARRAY[{ids}] AS ids
              FROM {tables} WHERE {where} ORDER BY {kind}, {first}, {second}, {ids}) best
            ORDER BY first, second, ids LIMIT %(limit)s""",
        args,
    ).fetchall()
    return [_to_option(row, q.passengers) for row in rows]


def _days(count: int) -> str:
    return f"{abs(count)} day{'s' if abs(count) != 1 else ''} {'later' if count > 0 else 'earlier'} than asked"


def _trade_offs(option: Option, q: FareSearch, distances: dict[str, int]) -> list[str]:
    """Plain facts the agent can use to explain what the traveler gives up or gains."""
    out, back = option.outbound, option.inbound
    notes = []
    if shift := (out.departs.date() - q.depart_date).days:
        notes.append(f"Leaves {_days(shift)}")
    if back and (shift := (back.departs.date() - q.return_date).days):
        notes.append(f"Returns {_days(shift)}")
    if out.origin in distances:
        notes.append(f"Uses {out.origin_city} ({out.origin}), {distances[out.origin]} km from the airport asked for")
    if out.destination in distances:
        notes.append(
            f"Uses {out.destination_city} ({out.destination}), "
            f"{distances[out.destination]} km from the airport asked for"
        )
    for label, leg in (("Outbound", out), ("Return", back)):
        if not leg:
            continue
        if leg.stops:
            notes.append(f"{label}: {leg.stops} stop{'s' if leg.stops > 1 else ''}")
        if not (leg.checked_bag_kg or leg.checked_bags):
            extra = f", {option.currency} {leg.checked_bag_fee:.0f} per person to add" if leg.checked_bag_fee else ""
            notes.append(f"{label}: no checked bag included{extra}")
        if leg.changes_allowed is False:
            notes.append(f"{label}: changes not allowed")
        if leg.refundable is False:
            notes.append(f"{label}: not refundable")
    return notes


def _check_not_past(day: date) -> None:
    # A day of slack, because it can still be yesterday where the traveler is.
    if day < date.today() - timedelta(days=1):
        raise ToolError("past_date", "That date has already passed")


def _route(conn, origin: str, destination: str) -> tuple[list[dict], list[dict]]:
    origins, destinations = find_airports(conn, origin), find_airports(conn, destination)
    if {a["iata"] for a in origins} & {a["iata"] for a in destinations}:
        raise ToolError("same_place", "The origin and destination are the same")
    return origins, destinations


def search_fares(conn: psycopg.Connection, q: FareSearch) -> FareResults:
    """Find the cheapest options, the cheapest exact match and the fastest option."""
    _check_not_past(q.depart_date)
    origins, destinations = _route(conn, q.origin, q.destination)
    from_codes, to_codes = [a["iata"] for a in origins], [a["iata"] for a in destinations]

    distances: dict[str, int] = {}
    if q.include_nearby:
        near_from = {a.iata: a.distance_km for a in _nearby(conn, origins) if a.iata not in to_codes}
        near_to = {a.iata: a.distance_km for a in _nearby(conn, destinations) if a.iata not in from_codes}
        # On a short domestic route one airport can be near both ends. Leave it out.
        both = near_from.keys() & near_to.keys()
        near_from = {k: v for k, v in near_from.items() if k not in both}
        near_to = {k: v for k, v in near_to.items() if k not in both}
        from_codes, to_codes = from_codes + list(near_from), to_codes + list(near_to)
        distances = near_from | near_to

    if duffel.enabled():
        return _search_duffel(q, from_codes, to_codes, distances)
    asked = [[c for c in codes if c not in distances] for codes in (from_codes, to_codes)]
    exact = _find(conn, q, *asked, 0, "price", 1)
    options = _find(conn, q, from_codes, to_codes, q.flex_days, "price", MAX_OPTIONS)
    fastest = _find(conn, q, from_codes, to_codes, q.flex_days, "time", 1)
    _explain([*options, *exact, *fastest], exact[0] if exact else None, q, distances)

    closest = []
    if not options:
        rows = conn.execute(
            """SELECT depart_date FROM fares WHERE origin = ANY(%s) AND destination = ANY(%s)
                 AND depart_at > now() AND (%s::int IS NULL OR stops <= %s)
               GROUP BY depart_date ORDER BY abs(depart_date - %s), depart_date LIMIT 3""",
            (from_codes, to_codes, q.max_stops, q.max_stops, q.depart_date),
        ).fetchall()
        closest = sorted(r["depart_date"] for r in rows)
    return FareResults(
        options=options, exact_match=exact[0] if exact else None,
        fastest=fastest[0] if fastest else None, closest_dates=closest,
    )


def _explain(options: list[Option], exact: Option | None, q: FareSearch, distances: dict[str, int]) -> None:
    """Add the trade-offs, and the saving against the cheapest exact match."""
    for option in {id(o): o for o in options}.values():
        option.trade_offs = _trade_offs(option, q, distances) + option.trade_offs
        if exact:
            option.saving = max(exact.total_price - option.total_price, Decimal(0))


def _duffel(function, *args):
    """Call Duffel, turning a failure into something the agent can explain."""
    try:
        return function(*args)
    except duffel.SupplierError:
        raise ToolError("fare_search_unavailable", "The fare search is not answering. Offer to try again") from None


def _search_duffel(q: FareSearch, origins: list[str], destinations: list[str], distances: dict[str, int]) -> FareResults:
    """Search the exact request first, then nearby airports and the closest dates, up to a limit."""
    trips: dict[duffel.Trip, tuple] = {}
    for origin in origins:
        for destination in destinations:
            for shift in range(-q.flex_days, q.flex_days + 1):
                move = timedelta(days=shift)
                trip = duffel.Trip(origin, destination, q.depart_date + move, q.return_date and q.return_date + move)
                if trip.depart_date < date.today():
                    continue
                near = (origin in distances) + (destination in distances)
                trips[trip] = (near + bool(shift), abs(shift))  # (0, 0) is what the traveler asked for
    ordered = sorted(trips, key=trips.get)
    found = _duffel(duffel.search, ordered, q.passengers, q.max_stops)
    everything = [option for options in found.values() for option in options]
    options = duffel.best_of_each(everything)[:MAX_OPTIONS]
    exact = min((o for trip, os in found.items() if trips[trip] == (0, 0) for o in os), key=duffel.by_price, default=None)
    fastest = min(everything, key=duffel.by_time, default=None)
    _explain([o for o in (*options, exact, fastest) if o], exact, q, distances)

    coverage = []
    if len(found) < len(trips):
        coverage.append(f"Only {len(found)} of {len(trips)} combinations of dates and airports were searched: " + ", ".join(
            f"{t.origin} to {t.destination} on {t.depart_date}" + (f", back {t.return_date}" if t.return_date else "")
            for t in found) + ".")
    if q.return_date and q.flex_days:
        coverage.append("Both dates were moved together, so the length of the trip stays the same.")
    return FareResults(
        options=options, exact_match=exact, fastest=fastest, coverage=" ".join(coverage) or None, notice=TEST_NOTICE)


def _dates_duffel(q: CheapestDates, origin: str, destination: str, first: date, last: date) -> DateResults:
    """Search days spread evenly over the month, because one search for each day would be too many."""
    first = max(first, date.today())
    days = (last - first).days + 1
    count = min(days, duffel.MAX_SEARCHES)
    trips = []
    for n in range(count):
        day = first + timedelta(days=(n * (days - 1) // (count - 1)) if count > 1 else 0)
        trips.append(duffel.Trip(origin, destination, day, day + timedelta(days=q.trip_nights) if q.trip_nights else None))
    found = _duffel(duffel.search, trips, 1, q.max_stops)
    best = {trip: min(options, key=duffel.by_price) for trip, options in found.items() if options}
    coverage = None
    if len(found) < days:
        coverage = (f"Only {len(found)} of {days} days were searched, from {origin} to {destination}: {', '.join(str(t.depart_date) for t in found)}. "
                    "Other days may be cheaper. search_fares with flex_days checks the days around one of them.")
    return DateResults(
        dates=[
            DatePrice(depart_date=t.depart_date, return_date=t.return_date, price_per_person=o.price_per_person,
                      itinerary_id=o.itinerary_id)
            for t, o in sorted(best.items(), key=lambda item: (item[1].price_per_person, item[0].depart_date))[:5]],
        typical_price=None, currency=next((o.currency for o in best.values()), None),
        is_sample=True, coverage=coverage, notice=TEST_NOTICE,
    )


def cheapest_dates(conn: psycopg.Connection, q: CheapestDates) -> DateResults:
    """Find the 5 cheapest departure days in a month."""
    first = date.fromisoformat(q.month + "-01")
    last = first.replace(day=monthrange(first.year, first.month)[1])
    _check_not_past(last)
    origins, destinations = _route(conn, q.origin, q.destination)
    if duffel.enabled():
        return _dates_duffel(q, origins[0]["iata"], destinations[0]["iata"], first, last)
    if q.trip_nights:
        tables = ROUND_TRIP + " AND r.depart_date = o.depart_date + %(nights)s::int"
        columns = "o.price + r.price AS price, r.depart_date AS return_date, o.id || '_' || r.id AS itinerary_id"
        stops = "AND (%(stops)s::int IS NULL OR greatest(o.stops, r.stops) <= %(stops)s)"
    else:
        tables, columns = ONE_WAY, "o.price, NULL::date AS return_date, o.id AS itinerary_id"
        stops = "AND (%(stops)s::int IS NULL OR o.stops <= %(stops)s)"
    days = conn.execute(
        f"""WITH daily AS (
              SELECT DISTINCT ON (o.depart_date) o.depart_date, o.currency, o.is_sample, {columns}
              FROM {tables}
              WHERE o.origin = ANY(%(origins)s) AND o.destination = ANY(%(destinations)s)
                AND o.depart_date BETWEEN %(first)s AND %(last)s AND o.depart_at > now() {stops}
              ORDER BY o.depart_date, price, itinerary_id)
            SELECT *, (SELECT percentile_disc(0.5) WITHIN GROUP (ORDER BY price) FROM daily) AS typical
            FROM daily ORDER BY price, depart_date LIMIT 5""",
        {
            "origins": [a["iata"] for a in origins], "destinations": [a["iata"] for a in destinations],
            "first": first, "last": last, "nights": q.trip_nights, "stops": q.max_stops,
        },
    ).fetchall()
    return DateResults(
        dates=[DatePrice(price_per_person=d["price"], **{
            k: d[k] for k in ("depart_date", "return_date", "itinerary_id")}) for d in days],
        typical_price=days[0]["typical"] if days else None,
        currency=days[0]["currency"] if days else None,
        is_sample=any(d["is_sample"] for d in days),
    )


def get_itinerary(conn: psycopg.Connection, itinerary_id: str, passengers: int = 1) -> Option:
    """Look up an itinerary again at its current price."""
    if itinerary_id.startswith("off_") and duffel.enabled():
        if not re.fullmatch(r"off_\w+", itinerary_id, re.ASCII) or not (found := _duffel(duffel.get_option, itinerary_id)):
            raise ToolError("itinerary_unavailable", "That option is no longer available. Please search again")
        if found[1] != passengers:
            raise ToolError("other_passengers", f"That price is for {found[1]}. Search again for {passengers}")
        return found[0]
    ids = itinerary_id.split("_")
    row = None
    if len(ids) == 1:
        row = conn.execute(
            f"""SELECT {_leg_sql("o")} AS o, NULL::jsonb AS r, o.price AS price FROM {ONE_WAY}
                WHERE o.id = %s AND o.depart_at > now()""", ids).fetchone()
    elif len(ids) == 2:
        row = conn.execute(
            f"""SELECT {_leg_sql("o")} AS o, {_leg_sql("r")} AS r, o.price + r.price AS price
                FROM {ROUND_TRIP} WHERE o.id = %s AND r.id = %s AND o.depart_at > now()""", ids).fetchone()
    if not row:
        raise ToolError("itinerary_unavailable", "That option is no longer available. Please search again")
    return _to_option(row, passengers)


# --- Policy, booking requests and handoff ---------------------------------------

def get_policy_answer(conn: psycopg.Connection, question: str) -> PolicyAnswer:
    """Find up to 2 matching FAQ answers. The question must be in English."""
    rows = conn.execute(
        """WITH words AS (
             SELECT unnest(tsvector_to_array(to_tsvector('english', %s))) AS word
             EXCEPT SELECT unnest(tsvector_to_array(to_tsvector('english', %s)))
           ), query AS (SELECT string_agg(quote_literal(word), ' | ')::tsquery AS q FROM words)
           SELECT topic, question, answer FROM faq, query WHERE search @@ q
           ORDER BY ts_rank(search, q) DESC, id LIMIT 2""",
        (question[:500], COMMON_WORDS),
    ).fetchall()
    return PolicyAnswer(found=bool(rows), answers=rows)


def _reference(prefix: str) -> str:
    """A short code that is easy to say, without look-alike letters and digits."""
    return prefix + "".join(secrets.choice("ACDEFGHJKMNPQRTUVWXY34679") for _ in range(7))


def create_booking_request(
    conn: psycopg.Connection, q: BookingRequest, quoted: Decimal | None = None,
) -> BookingReceipt:
    """Save a request for a human agent to finalize. Repeating the call updates the open request.

    quoted is the price per person that the traveler saw. If it has gone up, nothing is saved.
    """
    option = get_itinerary(conn, q.itinerary_id, q.passengers)
    if quoted is not None and option.price_per_person > quoted:
        error = ToolError("price_changed", "The price has gone up. Tell the traveler the new total and ask if they still agree")
        error.option = option
        raise error
    row = conn.execute(
        """INSERT INTO booking_requests (reference, name, contact, language, passengers,
               itinerary_id, itinerary, total_price, currency, notes)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
           ON CONFLICT (contact, itinerary_id) WHERE status = 'new' DO UPDATE SET
               name = excluded.name, language = excluded.language, passengers = excluded.passengers,
               itinerary = excluded.itinerary, total_price = excluded.total_price,
               currency = excluded.currency, notes = excluded.notes, updated_at = now()
           RETURNING reference""",
        (_reference("FZ"), q.name, q.contact, q.language, q.passengers, q.itinerary_id,
         Jsonb(option.model_dump(mode="json")), option.total_price, option.currency, q.notes),
    ).fetchone()
    notice = "This is a request, not a confirmed booking. "
    return BookingReceipt(
        reference=row["reference"], itinerary=option,
        notice=notice + (TEST_NOTICE if option.itinerary_id.startswith("off_") else FARE_NOTICE))


def handoff_to_human(conn: psycopg.Connection, q: Handoff) -> HandoffReceipt:
    """Put the traveler in the queue for a human agent."""
    contact = q.contact
    if q.booking_reference:
        booking = conn.execute(
            "SELECT contact FROM booking_requests WHERE reference = %s", (q.booking_reference,)
        ).fetchone()
        if not booking:
            raise ToolError("unknown_reference", "No booking request has that reference")
        contact = contact or booking["contact"]
    reference = _reference("HH")
    conn.execute(
        """INSERT INTO handoffs (reference, reason, name, contact, language, booking_reference)
           VALUES (%s, %s, %s, %s, %s, %s)""",
        (reference, q.reason, q.name, contact, q.language, q.booking_reference),
    )
    return HandoffReceipt(reference=reference, needs_contact=contact is None)
