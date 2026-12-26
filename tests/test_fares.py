from datetime import date

import pytest
from pydantic import ValidationError

from farezy.models import CheapestDates, FareSearch
from farezy.tools import ToolError, cheapest_dates, find_airports, get_itinerary, nearby_airports, search_fares


def search(conn, origin="HYD", destination="DXB", depart_date="2035-03-10", **more):
    return search_fares(conn, FareSearch(origin=origin, destination=destination, depart_date=depart_date, **more))


def ids(result):
    return [o.itinerary_id for o in result.options]


def test_returns_three_cheapest_in_order(conn, add_fare):
    made = {p: add_fare("HYD", "DXB", "2035-03-10", p, airline=f"Air {p}") for p in (900, 600, 800, 700)}
    assert ids(search(conn)) == [made[600], made[700], made[800]]


def test_options_are_real_choices_not_the_same_flight_on_other_days(conn, add_fare):
    cheap = add_fare("HYD", "DXB", "2035-03-09", 500)
    add_fare("HYD", "DXB", "2035-03-10", 510)
    other_airline = add_fare("HYD", "DXB", "2035-03-10", 700, airline="Other Air")
    other_airport = add_fare("HYD", "SHJ", "2035-03-10", 600)
    assert ids(search(conn, flex_days=1, include_nearby=True)) == [cheap, other_airport, other_airline]


def test_exact_search_ignores_other_dates_and_airports(conn, add_fare):
    add_fare("HYD", "DXB", "2035-03-11", 100)
    add_fare("HYD", "SHJ", "2035-03-10", 100)
    right = add_fare("HYD", "DXB", "2035-03-10", 900)
    assert ids(search(conn)) == [right]


def test_flexible_dates_show_saving_and_trade_off(conn, add_fare):
    add_fare("HYD", "DXB", "2035-03-10", 900)
    cheap = add_fare("HYD", "DXB", "2035-03-08", 500)
    add_fare("HYD", "DXB", "2035-03-07", 100)  # outside 2 days
    result = search(conn, flex_days=2, passengers=2)
    best = result.options[0]
    assert best.itinerary_id == cheap
    assert (best.price_per_person, best.total_price, best.saving) == (500, 1000, 800)
    assert "Leaves 2 days earlier than asked" in best.trade_offs
    assert result.exact_match.total_price == 1800


def test_nearby_airports_are_searched_and_explained(conn, add_fare):
    add_fare("HYD", "DXB", "2035-03-10", 900)
    cheap = add_fare("VGA", "SHJ", "2035-03-10", 500)
    best = search(conn, include_nearby=True).options[0]
    assert best.itinerary_id == cheap
    assert any("Vijayawada (VGA)" in t for t in best.trade_offs)
    assert any("Sharjah (SHJ)" in t for t in best.trade_offs)


def test_round_trip_uses_cheapest_pair_not_cheapest_outbound(conn, add_fare):
    add_fare("HYD", "SHJ", "2035-03-10", 100)
    add_fare("SHJ", "HYD", "2035-03-17", 2000)
    out, back = add_fare("HYD", "DXB", "2035-03-10", 400), add_fare("DXB", "HYD", "2035-03-17", 300)
    best = search(conn, return_date="2035-03-17", include_nearby=True).options[0]
    assert (best.itinerary_id, best.price_per_person) == (f"{out}_{back}", 700)
    assert best.inbound.origin == "DXB"


def test_round_trip_never_returns_before_landing(conn, add_fare):
    add_fare("HYD", "DXB", "2035-03-10", 400)
    add_fare("DXB", "HYD", "2035-03-10", 300, depart_at="2035-03-10 09:00+00")
    assert search(conn, return_date="2035-03-10").options == []


def test_max_stops_applies_to_both_directions(conn, add_fare):
    add_fare("HYD", "DXB", "2035-03-10", 400)
    add_fare("DXB", "HYD", "2035-03-17", 100, stops=1)
    direct = add_fare("DXB", "HYD", "2035-03-17", 300)
    assert search(conn, return_date="2035-03-17", max_stops=0).options[0].itinerary_id.endswith(direct)


def test_fastest_is_reported_separately(conn, add_fare):
    add_fare("HYD", "DXB", "2035-03-10", 400, duration_minutes=500, stops=1)
    quick = add_fare("HYD", "DXB", "2035-03-10", 900, duration_minutes=200)
    result = search(conn)
    assert result.fastest.itinerary_id == quick
    assert "Outbound: 1 stop" in result.options[0].trade_offs


def test_missing_bag_is_a_trade_off(conn, add_fare):
    add_fare("HYD", "DXB", "2035-03-10", 400, checked_bag_kg=0, checked_bag_fee=2200, change_fee=None, refundable=False)
    assert search(conn).options[0].trade_offs == [
        "Outbound: no checked bag included, INR 2200 per person to add",
        "Outbound: changes not allowed",
        "Outbound: not refundable",
    ]


def test_times_are_local(conn, add_fare):
    add_fare("HYD", "DXB", "2035-03-10", 400)  # 06:00 UTC, 4 hours
    leg = search(conn).options[0].outbound
    assert (f"{leg.departs:%H:%M}", f"{leg.arrives:%H:%M}") == ("11:30", "14:00")


def test_no_match_gives_closest_dates(conn, add_fare):
    for day in ("2035-03-01", "2035-03-08", "2035-03-13", "2035-03-14"):
        add_fare("HYD", "DXB", day, 400)
    result = search(conn)
    assert result.options == []
    assert result.closest_dates == [date(2035, 3, 8), date(2035, 3, 13), date(2035, 3, 14)]


@pytest.mark.parametrize("name", ["bom", "Mumbai", " BOMBAY "])
def test_city_names_codes_and_old_names(conn, name):
    assert [a["iata"] for a in find_airports(conn, name)] == ["BOM"]


def test_city_with_several_airports(conn):
    assert [a["iata"] for a in find_airports(conn, "London")] == ["LGW", "LHR", "STN"]


def test_misheard_city_gets_a_suggestion(conn):
    with pytest.raises(ToolError) as error:
        search(conn, origin="Hydrabad")
    assert (error.value.code, error.value.suggestions) == ("unknown_place", ["Hyderabad"])


def test_nearby_is_sorted_and_stays_in_the_country(conn):
    assert [a.iata for a in nearby_airports(conn, "Dubai")] == ["SHJ", "AUH"]
    assert nearby_airports(conn, "Singapore") == []


@pytest.mark.parametrize("bad", [
    {"return_date": "2035-03-01"}, {"passengers": 0}, {"passengers": 10}, {"flex_days": 8},
    {"depart_date": "2035-02-30"}, {"origin": " "},
])
def test_bad_input_is_refused(conn, bad):
    with pytest.raises(ValidationError):
        search(conn, **bad)


def test_past_date_and_same_place(conn):
    with pytest.raises(ToolError, match="already passed"):
        search(conn, depart_date="2020-01-01")
    with pytest.raises(ToolError, match="same"):
        search(conn, origin="LHR", destination="London")


def test_cheapest_dates_one_way(conn, add_fare):
    for day, price in (("2035-02-28", 1), ("2035-03-05", 500), ("2035-03-05", 450), ("2035-03-09", 300),
                       ("2035-03-20", 900), ("2035-04-01", 1)):
        add_fare("HYD", "DXB", day, price)
    result = cheapest_dates(conn, CheapestDates(origin="HYD", destination="DXB", month="2035-03"))
    assert [(d.depart_date.day, d.price_per_person) for d in result.dates] == [(9, 300), (5, 450), (20, 900)]
    assert result.typical_price == 450


def test_cheapest_dates_round_trip(conn, add_fare):
    add_fare("HYD", "DXB", "2035-03-05", 100)
    add_fare("DXB", "HYD", "2035-03-12", 900)
    add_fare("HYD", "DXB", "2035-03-30", 300)
    add_fare("DXB", "HYD", "2035-04-06", 300)
    result = cheapest_dates(conn, CheapestDates(origin="HYD", destination="DXB", month="2035-03", trip_nights=7))
    assert [(d.depart_date.day, d.price_per_person) for d in result.dates] == [(30, 600), (5, 1000)]
    assert get_itinerary(conn, result.dates[0].itinerary_id).price_per_person == 600


def test_cheapest_dates_empty_month(conn):
    result = cheapest_dates(conn, CheapestDates(origin="HYD", destination="DXB", month="2035-03"))
    assert (result.dates, result.typical_price) == ([], None)
