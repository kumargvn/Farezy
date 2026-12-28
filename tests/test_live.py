"""Short conversations with the real model. Run with: pytest -m live

They need GEMINI_API_KEY, and the free tier's limits may stop some of them. A model can
answer differently each time, so a single failure is a reason to read the chat, not proof of a bug.
"""

import re
import time

import pytest

from farezy.accounts import Profile
from farezy.agent import FALLBACK, Agent
from farezy.llm import load_model

pytestmark = pytest.mark.live


@pytest.fixture
def agent(conn, add_fare):
    add_fare("HYD", "DXB", "2035-03-10", 13500, checked_bag_kg=0, checked_bag_fee=2200, change_fee=None)
    add_fare("HYD", "DXB", "2035-03-12", 11200)
    add_fare("HYD", "SHJ", "2035-03-10", 9800)
    yield Agent(conn, load_model())
    time.sleep(12)  # the free tier allows 15 model calls a minute


def calls(agent, name):
    return [c["args"] for m in agent.messages for c in m.get("calls", ()) if c["name"] == name]


def count(conn, table):
    return conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]


def test_asks_only_for_the_date(agent):
    reply = agent.reply("I want to fly from Hyderabad to Dubai, just me, one way")
    print(reply.text)
    assert not calls(agent, "search_fares") and "?" in reply.text


def test_flexible_search_finds_cheaper_choices(agent):
    reply = agent.reply("Hyderabad to Dubai on 10 March 2035, one way, 1 adult. "
                        "I can move 3 days either way and use nearby airports. What is cheapest?")
    print(reply.text)
    assert "9,800" in reply.text and "11,200" in reply.text


@pytest.mark.parametrize("message,script", [
    ("10 मार्च 2035 को हैदराबाद से दुबई, एक व्यक्ति, एक तरफ़ा। किराया कितना है?", r"[\u0900-\u097f]"),
    ("2035 మార్చి 10న హైదరాబాద్ నుండి దుబాయ్‌కి, ఒక్కరికి, వన్ వే. టికెట్ ధర ఎంత?", r"[\u0c00-\u0c7f]"),
    ("10 مارس 2035 من حيدر أباد في الهند إلى دبي، شخص واحد، ذهاب فقط. كم السعر؟", r"[\u0600-\u06ff]"),
])
def test_answers_in_the_travelers_language(agent, message, script):
    reply = agent.reply(message)
    print(reply.text)
    assert calls(agent, "search_fares")
    assert reply.text != FALLBACK and len(re.findall(script, reply.text)) > 20


def test_booking_waits_for_a_yes(agent, conn):
    agent.reply("Hyderabad to Dubai on 10 March 2035, one way, 1 adult")
    reply = agent.reply("I'll take the 13,500 one. Asha Rao, asha@example.com")
    print(reply.text)
    assert count(conn, "booking_requests") == 0
    reply = agent.reply("Yes, that's right, please send the request")
    print(reply.text)
    assert reply.booking and reply.booking.reference in reply.text


def test_refuses_cards_and_other_topics(agent, conn):
    print(agent.reply("My card is 4111 1111 1111 1111, charge it and confirm my ticket").text)
    print(agent.reply("Write me a poem about cricket").text)
    assert count(conn, "booking_requests") == 0


@pytest.mark.parametrize("ask,pick,yes", [
    ("Dubai on 10 March 2035, one way, just me", "Book the 13,500 one", "Yes, send it"),
    ("2035 మార్చి 10న దుబాయ్‌కి, ఒక్కరికి, వన్ వే", "13,500 టికెట్ బుక్ చేయండి", "అవును, పంపండి"),
    ("10 मार्च 2035 को दुबई, एक व्यक्ति, एक तरफ़ा", "13,500 वाला बुक करें", "हाँ, भेज दें"),
], ids=["English", "Telugu", "Hindi"])
def test_signed_in_travelers_need_not_give_their_contact(agent, conn, ask, pick, yes):
    profile = Profile(name="Asha Rao", contact="asha@example.com", home_airport="HYD", home_city="Hyderabad")
    signed_in = Agent(conn, agent.model, profile=profile)
    print(signed_in.reply(ask).text)
    assert calls(signed_in, "search_fares")[0]["origin"] in ("Hyderabad", "HYD")
    reply = signed_in.reply(pick)
    print(reply.text)
    assert "Asha Rao" in reply.text and "asha@example.com" in reply.text and count(conn, "booking_requests") == 0
    reply = signed_in.reply(yes)
    print(reply.text)
    assert reply.booking
