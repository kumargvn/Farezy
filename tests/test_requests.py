import pytest
from pydantic import ValidationError

from farezy.models import BookingRequest, Handoff, has_card_number
from farezy.tools import ToolError, create_booking_request, get_policy_answer, handoff_to_human

CARD = "4111 1111 1111 1111"  # standard test number


@pytest.fixture
def request_for(conn, add_fare):
    fare = add_fare("HYD", "DXB", "2035-03-10", 500)

    def make(**changes):
        return BookingRequest(**{"name": "Asha Rao", "contact": "asha@example.com", "itinerary_id": fare} | changes)
    return make


def test_booking_request_is_saved_and_never_confirmed(conn, request_for):
    receipt = create_booking_request(conn, request_for(passengers=3, language="te", notes="Window seat"))
    row = conn.execute("SELECT * FROM booking_requests").fetchone()
    assert receipt.confirmed is False and "not a confirmed booking" in receipt.notice
    assert (row["reference"], row["total_price"], row["status"], row["language"]) == (receipt.reference, 1500, "new", "te")
    assert row["itinerary"]["outbound"]["destination"] == "DXB"


def test_repeated_request_updates_the_open_one(conn, request_for):
    first = create_booking_request(conn, request_for())
    second = create_booking_request(conn, request_for(contact="ASHA@example.com", passengers=2))
    rows = conn.execute("SELECT passengers, total_price FROM booking_requests").fetchall()
    assert first.reference == second.reference
    assert rows == [{"passengers": 2, "total_price": 1000}]


def test_a_request_an_agent_has_started_is_not_overwritten(conn, request_for):
    first = create_booking_request(conn, request_for())
    conn.execute("UPDATE booking_requests SET status = 'in_progress'")
    assert create_booking_request(conn, request_for()).reference != first.reference


@pytest.mark.parametrize("bad_id", ["", "nope", "T0_T0", "a_b_c"])
def test_unknown_itinerary_is_refused(conn, request_for, bad_id):
    with pytest.raises(ToolError) as error:
        create_booking_request(conn, request_for(itinerary_id=bad_id))
    assert error.value.code == "itinerary_unavailable"


@pytest.mark.parametrize("changes", [
    {"name": CARD}, {"contact": CARD}, {"notes": f"card is {CARD} thanks"}, {"notes": "4111-1111-1111-1111"},
])
def test_card_numbers_are_refused_and_not_repeated(request_for, changes):
    with pytest.raises(ValidationError) as error:
        request_for(**changes)
    assert "1111" not in str(error.value)


def test_card_check_allows_ordinary_numbers():
    assert has_card_number("x4111111111111111 05/30")
    assert not has_card_number("Call +91 98765 43210 or 040 1234 5678")


@pytest.mark.parametrize("contact,saved", [
    ("+91 98765-43210", "+919876543210"), ("(040) 1234 5678", "04012345678"), ("A.B@Example.com", "a.b@example.com"),
])
def test_contacts_are_tidied(request_for, contact, saved):
    assert request_for(contact=contact).contact == saved


@pytest.mark.parametrize("contact", ["", "12345", "asha@", "asha at example"])
def test_bad_contacts_are_refused(request_for, contact):
    with pytest.raises(ValidationError):
        request_for(contact=contact)


@pytest.mark.parametrize("name", ["ఆశ", "आशा", "José", "O'Neil"])
def test_names_in_any_script(request_for, name):
    assert request_for(name=name).name == name


def test_handoff_without_contact_asks_for_one(conn):
    receipt = handoff_to_human(conn, Handoff(reason="Group of 14"))
    assert receipt.needs_contact
    assert conn.execute("SELECT reason FROM handoffs").fetchone()["reason"] == "Group of 14"


def test_handoff_uses_the_booking_contact(conn, request_for):
    booking = create_booking_request(conn, request_for())
    assert not handoff_to_human(conn, Handoff(reason="Wants a call", booking_reference=booking.reference)).needs_contact


def test_handoff_refuses_unknown_reference_and_cards(conn):
    with pytest.raises(ToolError, match="reference"):
        handoff_to_human(conn, Handoff(reason="Help", booking_reference="FZ0"))
    with pytest.raises(ValidationError):
        Handoff(reason=f"Pay with {CARD}")


@pytest.mark.parametrize("question,topic", [
    ("How much luggage can I bring?", "baggage"),
    ("Can I change the date of my ticket?", "changes"),
    ("Will I get my money back if I cancel my flight?", "cancellation"),
    ("Can I pay with a credit card?", "payment"),
    ("Do I need a visa for Dubai?", "documents"),
    ("My mother needs a wheelchair", "passengers"),
])
def test_policy_answers(conn, question, topic):
    result = get_policy_answer(conn, question)
    assert result.found and result.answers[0]["topic"] == topic


@pytest.mark.parametrize("question", ["What is the weather in Dubai?", "Book a flight please", "Tell me a joke", "", "' | !("])
def test_unknown_questions_are_not_guessed(conn, question):
    assert not get_policy_answer(conn, question).found
