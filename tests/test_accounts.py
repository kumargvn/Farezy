"""Signing in and the saved profile, with a stand-in for Google."""

import json
from contextlib import nullcontext

import pytest
from fastapi.testclient import TestClient

from farezy import accounts, server
from farezy.agent import SAVED_CONTACT, SAVED_NAME, Agent
from test_agent import SEARCH, Script, call, count, say

ASHA = {"sub": "1001", "name": "Asha Rao", "email": "Asha@example.com"}
RAVI = {"sub": "1002", "name": "Ravi", "email": "ravi@example.com"}
PEOPLE = {"asha": ASHA, "ravi": RAVI}


def google(credential):
    if credential not in PEOPLE:
        raise accounts.SignInError("no")
    return PEOPLE[credential]


@pytest.fixture
def web(conn):
    script = Script()
    made = TestClient(server.create_app(model=lambda: script, connection=lambda: nullcontext(conn), verify=google))
    made.script = script
    return made


def enter(web, who="asha"):
    body = web.post("/api/sign-in", json={"credential": who}).json()
    return {"Authorization": f"Bearer {body['token']}"}, body["profile"]


def test_profile_is_there_on_the_next_visit(web, conn):
    me, profile = enter(web)
    assert (profile["name"], profile["contact"]) == ("Asha Rao", "asha@example.com")
    changes = {"name": "Asha R", "contact": "+91 98765 43210", "home_airport": "HYD", "language": "te-IN"}
    assert web.put("/api/profile", json=changes, headers=me).status_code == 200
    again, profile = enter(web)
    assert again != me and count(conn, "travelers") == 1
    assert profile == changes | {"contact": "+919876543210", "home_city": "Hyderabad"}


def test_travelers_only_reach_their_own_profile(web):
    asha, _ = enter(web)
    ravi, _ = enter(web, "ravi")
    web.put("/api/profile", json={"name": "Changed", "contact": "new@example.com"}, headers=ravi)
    assert web.get("/api/profile", headers=asha).json()["name"] == "Asha Rao"
    for headers in ({}, {"Authorization": "Bearer nope"}, {"Authorization": "Bearer "}):
        for ask in (web.get, web.delete):
            assert ask("/api/profile", headers=headers).json()["error"] == "signed_out"


def test_token_is_not_stored(web, conn):
    me, _ = enter(web)
    assert me["Authorization"].split()[1] not in str(conn.execute("SELECT * FROM sessions").fetchall())


def test_sessions_end(web, conn):
    first, _ = enter(web)
    second, _ = enter(web)
    assert web.post("/api/sign-out", headers=first).status_code == 204
    assert web.get("/api/profile", headers=first).status_code == 401
    assert web.get("/api/profile", headers=second).status_code == 200
    conn.execute("UPDATE sessions SET expires_at = now()")
    assert web.get("/api/profile", headers=second).status_code == 401


def test_deleting_the_profile_signs_out_everywhere(web, conn):
    first, _ = enter(web)
    second, _ = enter(web)
    assert web.delete("/api/profile", headers=first).status_code == 204
    assert web.get("/api/profile", headers=second).status_code == 401
    assert count(conn, "travelers") == count(conn, "sessions") == 0


@pytest.mark.parametrize("change", [
    {"name": "4111 1111 1111 1111"}, {"contact": "nope"}, {"home_airport": "hyd"}, {"language": "xx"}, {"name": ""},
])
def test_bad_profiles_are_refused(web, change):
    me, before = enter(web)
    good = {"name": "Asha", "contact": "asha@example.com"}
    assert web.put("/api/profile", json=good | change, headers=me).status_code == 422
    assert web.put("/api/profile", json=good | {"home_airport": "ZZZ"}, headers=me).json()["error"] == "bad_profile"
    assert web.get("/api/profile", headers=me).json() == before


def test_sign_in_problems(web, conn, monkeypatch):
    assert web.post("/api/sign-in", json={"credential": "someone"}).json()["error"] == "sign_in_failed"
    monkeypatch.setattr(server, "SIGN_IN_LIMITS", ((60, 1, 1),))
    real = TestClient(server.create_app(connection=lambda: nullcontext(conn)))
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.setattr(accounts, "GOOGLE_CLIENT_ID", "")
    assert real.post("/api/sign-in", json={"credential": "x"}).json()["error"] == "sign_in_unavailable"
    assert real.post("/api/sign-in", json={"credential": "x"}).status_code == 429
    assert count(conn, "travelers") == 0


def test_google_token_must_be_for_this_site(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "ours")
    asked = []
    monkeypatch.setattr(accounts.id_token, "verify_oauth2_token", lambda token, _, audience, **__: asked.append((token, audience)) or ASHA)
    assert accounts.verify_google("theirs") == ASHA and asked == [("theirs", "ours")]

    def refuse(*_, **__):
        raise ValueError("wrong audience")
    monkeypatch.setattr(accounts.id_token, "verify_oauth2_token", refuse)
    with pytest.raises(accounts.SignInError):
        accounts.verify_google("theirs")


# --- The chat ---------------------------------------------------------------------

def booking(fare):
    return call("create_booking_request", name=SAVED_NAME, contact=SAVED_CONTACT, itinerary_id=fare)


def test_chat_books_with_the_saved_contact_and_never_shows_it_to_the_model(web, conn, add_fare):
    fare = add_fare("HYD", "DXB", "2035-03-10", 13500)
    me, _ = enter(web)
    web.script.turns = [
        call("search_fares", **SEARCH), say("INR 13,500, direct."),
        booking(fare), say(f"INR 13,500 for {SAVED_NAME}, {SAVED_CONTACT}. Send it?"),
        booking(fare), say("Sent."),
    ]
    ask = lambda text, **more: web.post("/api/chat", json={"text": text, **more}, headers=me).json()  # noqa: E731
    chat = {"chat_id": ask("Hyderabad to Dubai, 10 March 2035")["chat_id"]}
    assert ask("Book it", **chat)["text"] == "INR 13,500 for Asha Rao, asha@example.com. Send it?"
    assert count(conn, "booking_requests") == 0  # they had not seen which contact it would use
    assert ask("Yes", **chat)["booking"]
    row = conn.execute("SELECT name, contact FROM booking_requests").fetchone()
    assert row == {"name": "Asha Rao", "contact": "asha@example.com"}
    stored = json.dumps(conn.execute("SELECT messages FROM chats").fetchone()["messages"])
    for text in (json.dumps(web.script.sent), stored):
        assert "Asha" not in text and "asha@" not in text


def test_model_knows_the_home_airport_but_not_the_name(conn):
    seen = []
    script = Script(say("Hello"), say("Hello"))
    generate = script.generate
    script.generate = lambda system, *rest: seen.append(system) or generate(system, *rest)
    profile = accounts.Profile(name="Asha Rao", contact="asha@example.com", home_airport="HYD", home_city="Hyderabad")
    Agent(conn, script, profile=profile).reply("Hi")
    Agent(conn, script).reply("Hi")
    assert "Hyderabad (HYD)" in seen[0] and "Asha" not in seen[0] and "asha@" not in seen[0]
    assert SAVED_CONTACT not in seen[1]


def test_guests_have_no_saved_contact(conn, add_fare):
    fare = add_fare("HYD", "DXB", "2035-03-10", 13500)
    script = Script(call("search_fares", **SEARCH), say(f"INR 13,500. Send it for {SAVED_CONTACT}?"),
                    say("INR 13,500. What is your name?"), booking(fare), say("What is your email?"))
    agent = Agent(conn, script)
    assert SAVED_CONTACT not in agent.reply("Hyderabad to Dubai, 10 March 2035").text
    agent.reply("Yes")
    assert count(conn, "booking_requests") == 0


def test_an_ended_session_is_not_answered_as_a_guest(web):
    reply = web.post("/api/chat", json={"text": "Hi"}, headers={"Authorization": "Bearer old"})
    assert reply.status_code == 401 and web.script.sent == []
