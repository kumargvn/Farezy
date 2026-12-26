"""Conversations with a scripted model, so they need no key and always run the same way."""

import json

import pytest

from farezy.agent import FALLBACK, TOOL_SPECS, Agent, ChatError, find_problem
from farezy.llm import ModelError
from farezy.models import CARD_REMOVED

CARD = "4111 1111 1111 1111"  # standard test number
SEARCH = {"origin": "Hyderabad", "destination": "Dubai", "depart_date": "2035-03-10"}


def say(text):
    return {"role": "model", "text": text, "calls": []}


def call(tool, **args):
    return {"role": "model", "text": "", "calls": [{"id": "c1", "name": tool, "args": args}]}


class Script:
    """Plays back turns in order and keeps what the agent sent."""

    def __init__(self, *turns):
        self.turns, self.sent = list(turns), []

    def generate(self, system, messages, tools):
        self.sent.append(json.loads(json.dumps(messages)))
        turn = self.turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        return turn

    def last_result(self):
        return self.sent[-1][-1]["results"][0]["result"]


@pytest.fixture
def fare(add_fare):
    return add_fare("HYD", "DXB", "2035-03-10", 13500)


def count(conn, table):
    return conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]


def test_full_conversation_saves_a_request(conn, fare):
    model = Script(
        say("Which day do you want to leave?"),
        call("search_fares", **SEARCH, passengers=2), say("INR 27,000 for two, direct."),
        say("INR 27,000 for Asha Rao, asha@example.com. Shall I send it?"),
        call("create_booking_request", name="Asha Rao", contact="Asha@example.com", itinerary_id=fare, passengers=2),
        say("Your request is with a human agent."),
    )
    agent = Agent(conn, model)
    assert agent.reply("Hyderabad to Dubai for 2").booking is None
    assert agent.reply("10 March 2035").text == "INR 27,000 for two, direct."
    agent.reply("Good. I'm Asha Rao, asha@example.com")
    assert count(conn, "booking_requests") == 0
    reply = agent.reply("Yes, send it")
    row = conn.execute("SELECT * FROM booking_requests").fetchone()
    assert (row["reference"], row["total_price"], row["passengers"]) == (reply.booking.reference, 27000, 2)
    assert reply.booking.confirmed is False


def test_card_numbers_never_reach_the_model_or_the_database(conn):
    model = Script(say("Card details are never needed here."))
    Agent(conn, model).reply(f"Pay with {CARD} please")
    stored = json.dumps(conn.execute("SELECT messages FROM chats").fetchone()["messages"])
    assert CARD_REMOVED in model.sent[0][0]["text"]
    assert "1111" not in json.dumps(model.sent) + stored


def test_invented_price_is_held_back_and_corrected(conn, fare):
    model = Script(call("search_fares", **SEARCH), say("Only INR 9,999!"), say("It costs INR 13,500."))
    reply = Agent(conn, model).reply("Hyderabad to Dubai, 10 March 2035")
    assert reply.text == "It costs INR 13,500."
    assert model.sent[-1][-1]["role"] == "check" and "9999" in model.sent[-1][-1]["text"]


def test_second_invented_price_gives_the_fallback(conn):
    agent = Agent(conn, Script(say("INR 9,999"), say("INR 8,888"), say("Hello again")))
    assert agent.reply("Cheapest fare to Dubai?").text == FALLBACK
    assert agent.reply("Hi").text == "Hello again"


def test_endless_tool_calls_stop(conn):
    model = Script(*[call("nearby_airports", city="Dubai")] * 20)
    assert Agent(conn, model).reply("Airports near Dubai?").text == FALLBACK
    assert len(model.turns) > 0


@pytest.mark.parametrize("first,second", [
    ("Hyderabad to Dubai, 10 March 2035", "The cheapest. Asha, asha@example.com"),  # new contact
    ("I'm Asha, asha@example.com", "Book the cheapest to Dubai on 10 March 2035"),  # new option
])
def test_request_waits_until_the_traveler_can_agree(conn, fare, first, second):
    book = call("create_booking_request", name="Asha", contact="asha@example.com", itinerary_id=fare)
    search = call("search_fares", **SEARCH)
    turns = [search, say("INR 13,500"), book] if "Dubai" in first else [say("Hello"), search, book]
    model = Script(*turns, say("Shall I send it?"), book, say("Sent"))
    agent = Agent(conn, model)
    agent.reply(first)
    assert agent.reply(second).booking is None
    assert model.last_result()["error"] == "not_agreed_yet"
    assert agent.reply("Yes").booking


@pytest.mark.parametrize("typed,contact,ok", [
    ("asha@example.com", "ASHA@example.com", True),
    ("98765 43210", "+919876543210", True),
    ("९८७६५४३२१०", "+91 98765 43210", True),
    ("no thanks", "guest@example.com", False),
    ("98765 43210", "+919999999999", False),
])
def test_contact_must_come_from_the_traveler(conn, typed, contact, ok):
    model = Script(call("handoff_to_human", reason="Group of 14", contact=contact), say("Done"))
    reply = Agent(conn, model).reply(f"We are 14 people. {typed}")
    assert (reply.handoff is not None) == ok == (count(conn, "handoffs") == 1)


def test_handoff_asks_for_a_contact_once(conn):
    handoff = call("handoff_to_human", reason="Group of 14")
    model = Script(handoff, say("What is your email?"), handoff, say("Done"))
    agent = Agent(conn, model)
    assert agent.reply("We are 14 people").handoff is None
    assert model.last_result()["error"] == "contact_needed"
    assert agent.reply("I'd rather not say").handoff.needs_contact


@pytest.mark.parametrize("name,args,error", [
    ("search_fares", SEARCH | {"origin": "Hydrabad"}, "unknown_place"),
    ("search_fares", SEARCH | {"passengers": 12}, "invalid_input"),
    ("search_fares", {}, "invalid_input"),
    ("delete_everything", {}, "unknown_tool"),
])
def test_tool_problems_go_back_to_the_model(conn, name, args, error):
    model = Script(call(name, **args), say("Which city?"))
    assert Agent(conn, model).reply("Hello").text == "Which city?"
    assert model.last_result()["error"] == error


def test_failed_model_call_leaves_the_chat_unchanged(conn):
    model = Script(say("Hi"), ModelError("down"), say("Back"))
    agent = Agent(conn, model)
    agent.reply("Hello")
    with pytest.raises(ModelError):
        agent.reply("Are you there?")
    agent.reply("Are you there?")
    assert [m["text"] for m in model.sent[-1]] == ["Hello", "Hi", "Are you there?"]


def test_chat_can_continue_elsewhere(conn):
    first = Agent(conn, Script(say("Hi")))
    first.reply("నమస్తే")
    model = Script(say("Still here"))
    Agent(conn, model, first.chat_id).reply("Hello?")
    assert model.sent[0][0]["text"] == "నమస్తే"
    with pytest.raises(ChatError):
        Agent(conn, model, "nope")


def test_old_chats_are_deleted(conn):
    conn.execute("INSERT INTO chats VALUES ('old', '[]', now() - interval '31 days'), ('new', '[]', now())")
    Agent(conn, Script())
    assert [r["id"] for r in conn.execute("SELECT id FROM chats")] == ["new"]


@pytest.mark.parametrize("text", ["", "  ", "x" * 2001])
def test_unusable_messages(conn, text):
    with pytest.raises(ChatError):
        Agent(conn, Script()).reply(text)


RESULT = [
    {"role": "user", "text": "Budget 15000. Call me on 98765 43210"},
    {"role": "tool", "results": [{"id": "1", "name": "search_fares", "result": {
        "total_price": "112000.00", "price": "13500.50", "fee": "500.00", "reference": "FZACD3467"}}]},
]


@pytest.mark.parametrize("text", [
    "INR 1,12,000 or ₹112,000", "13.500,50", "१,१२,००० रुपये", "Within your 15,000 budget", "Fee ₹500",
    "Leaves 12.03.2027 at 06:30, 3h55", "I have +91 98765-43210", "I have 9876543210", "Reference FZACD3467",
])
def test_true_facts_pass(text):
    assert find_problem(text, RESULT) is None


@pytest.mark.parametrize("text", [
    "", "INR 1,13,000", "₹113000", "१३,६०० रुपये", "Fee ₹600", "Rs.2200", "Reference FZACD3469",
])
def test_invented_facts_are_caught(text):
    assert find_problem(text, RESULT)


def test_tool_schemas_use_only_common_keywords():
    allowed = {"type", "description", "minimum", "maximum", "required", "properties"}
    for spec in TOOL_SPECS:
        for schema in (spec["schema"], *spec["schema"]["properties"].values()):
            assert schema["type"] and set(schema) <= allowed


@pytest.mark.parametrize("text,ok", [
    ("దుబాయ్ టికెట్ ధర ఐదు వందల రూపాయల నుండి మొదలవుతుంది.", False),
    ("किराया पाँच सौ रुपये है।", False),
    ("It costs five hundred rupees.", False),
    ("விலை ஐந்நூறு ரூபாய்.", False),
    ("ಬೆಲೆ ಐದು ನೂರು ರೂಪಾಯಿ.", False),
    ("വില അഞ്ഞൂറ് രൂപയാണ്.", False),
    ("भाडे पाचशे रुपये आहे.", False),
    ("விலை 500 ரூபாய்.", True),
    ("It costs 500 rupees.", True),
    ("ధర 500 రూపాయలు.", True),
    ("किराया 500 रुपये है।", True),
])
def test_amounts_in_words_are_held_back(text, ok):
    assert (find_problem(text, []) is None) == ok


def test_the_cheapest_means_the_cheapest(conn, add_fare):
    """The page numbers the options, and a dearer one is not requested without asking again."""
    asked = add_fare("HYD", "DXB", "2035-03-10", 13500)
    cheapest = add_fare("HYD", "DXB", "2035-03-09", 11200)
    for hour in (6, 9):
        add_fare("HYD", "SHJ", "2035-03-10", 12000 + hour, depart_at=f"2035-03-10T{hour:02}:00Z")
    book = {"name": "Asha", "contact": "asha@example.com"}
    dearer = call("create_booking_request", **book, itinerary_id=asked)
    model = Script(
        call("search_fares", **SEARCH, flex_days=2, include_nearby=True), say("INR 11,200"),
        say("The one for INR 13,500?"), dearer, say("I picked a dearer one. Which one?"),
        call("create_booking_request", **book, itinerary_id=cheapest), say("Sent"))
    agent = Agent(conn, model)
    shown = agent.reply("Hyderabad to Dubai around 10 March 2035").options
    prices = [int(o.total_price) for o in shown]
    assert shown[0].itinerary_id == cheapest and asked in [o.itinerary_id for o in shown] and prices == sorted(prices)
    agent.reply("Book the cheapest one. Asha, asha@example.com")
    assert agent.reply("Yes").booking is None and model.last_result()["error"] == "cheaper_option"
    assert agent.reply("The cheapest, yes").booking.itinerary.itinerary_id == cheapest
