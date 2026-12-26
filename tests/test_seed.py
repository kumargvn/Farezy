from datetime import date

from farezy.models import BookingRequest, FareSearch
from farezy.seed import read_csv, sample_fares, seed
from farezy.tools import create_booking_request, search_fares

START = date(2035, 3, 1)


def test_sample_fares_are_repeatable_and_unique():
    rows = list(sample_fares(START, 30))
    assert rows == list(sample_fares(START, 30))
    assert len({r[0] for r in rows}) == len(rows)


def test_every_sample_route_can_be_searched_both_ways(conn):
    seed(conn, START, 20)
    for route in read_csv("routes.csv"):
        result = search_fares(conn, FareSearch(
            origin=route["origin"], destination=route["destination"],
            depart_date="2035-03-05", return_date="2035-03-12"))
        assert result.options and result.options[0].is_sample, route


def test_loading_again_keeps_booking_requests(conn):
    count = seed(conn, START, 10)
    best = search_fares(conn, FareSearch(origin="HYD", destination="DXB", depart_date="2035-03-05")).options[0]
    create_booking_request(conn, BookingRequest(name="Asha", contact="+919876543210", itinerary_id=best.itinerary_id))
    assert seed(conn, START, 10) == count
    assert conn.execute("SELECT count(*) AS n FROM fares").fetchone()["n"] == count
    assert conn.execute("SELECT count(*) AS n FROM booking_requests").fetchone()["n"] == 1
