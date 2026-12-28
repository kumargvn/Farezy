"""The test log: what is written for each request, what is hidden, and who can read it."""

import csv
import io
from contextlib import nullcontext

import pytest
from fastapi.testclient import TestClient

from farezy import server, testlog
from farezy.agent import FALLBACK
from farezy.llm import ModelError
from test_agent import SEARCH, call, say
from test_server import FakeSpeech, client, record  # noqa: F401  (client is a fixture)

KEY = "a-long-test-key/+="

@pytest.fixture
def lines(conn):
    """The log as a spreadsheet reads it, oldest first."""
    return lambda: list(csv.DictReader(io.StringIO(testlog.to_csv(testlog.read(conn)).removeprefix("\ufeff"))))[::-1]

def test_a_chat_is_logged_with_its_search_and_fares(client, lines, add_fare):  # noqa: F811
    add_fare("HYD", "DXB", "2035-03-10", 13500)
    web = client(call("search_fares", **SEARCH), say("INR 13,500, direct."))
    chat = web.post("/api/chat", json={"text": "హైదరాబాద్ నుండి దుబాయ్", "spoken": True, "lang": "te-IN"}).json()
    [line] = lines()
    assert line["chat_id"] == chat["chat_id"][:8] and line["traveler_said"] == "హైదరాబాద్ నుండి దుబాయ్"
    assert (line["input"], line["language"], line["outcome"], line["problem"]) == ("spoken", "te-IN", "ok", "")
    assert "origin=Hyderabad" in line["searches"] and line["searches"].endswith("1 found")
    assert line["fares_found"] == "1" and line["fares"].startswith("INR 13,500: HYD-DXB 2035-03-10")
    assert float(line["total_seconds"]) >= 0 and line["ai_seconds"] and line["tool_seconds"]

def test_the_log_says_why_no_fares_were_shown(client, lines):  # noqa: F811
    web = client(
        call("search_fares", **SEARCH | {"origin": "Austin", "destination": "Boston"}), say("Please give me your email."),
        call("search_fares", origin="Hyderabad"), say("INR 99,999"), say("INR 99,999"),
        ModelError("Check GEMINI_API_KEY"), RuntimeError("a mistake"),
    )
    for _ in range(4):
        web.post("/api/chat", json={"text": "Austin to Boston"})
    unknown, held_back, no_model, crash = lines()
    assert "unknown_place: No airport found for 'Austin'" in unknown["searches"] and unknown["fares_found"] == ""
    assert held_back["outcome"] == "fallback" and held_back["farezy_answered"] == FALLBACK
    assert "99999" in held_back["problem"] and "invalid_input: destination" in held_back["searches"]
    assert (no_model["outcome"], no_model["problem"]) == ("ai_unavailable", "Check GEMINI_API_KEY")
    assert (crash["outcome"], crash["problem"]) == ("unavailable", "RuntimeError: a mistake")

def test_listening_and_speaking_are_logged(conn, client, lines):  # noqa: F811
    chat_id = client(say("Hello")).post("/api/chat", json={"text": "Hi"}).json()["chat_id"]
    speech = FakeSpeech()
    web = TestClient(server.create_app(speech=lambda: speech, connection=lambda: nullcontext(conn)))
    record(web, lang="auto")
    web.post("/api/speak", json={"chat_id": chat_id, "lang": "te-IN"})
    speech.problem = ModelError("used up", limit_reached=True)
    record(web)
    assert [(x["kind"], x["language"], x["traveler_said"], x["outcome"], x["problem"]) for x in lines()[1:]] == [
        ("listen", "te-IN", "దుబాయ్", "ok", ""), ("speak", "te-IN", "", "ok", ""), ("listen", "", "", "speech_limit", "used up")]

@pytest.mark.parametrize("text,kept", [
    ("I'm at asha@example.com.", "I'm at [email hidden]"), ("Call +91 98765 43210 now", "Call [phone hidden] now"),
    ("(040) 2345-6789", "([phone hidden]"), ("౯౮౭౬౫౪౩౨౧౦", "[phone hidden]"), ("మెయిల్ a.b@x.co.in, సరే", "మెయిల్ [email hidden], సరే"),
    *[(same, same) for same in ("2027-01-15 to 2027-01-22", "15/01/2027", "15 01 2027", "INR 13,500 or 13500.00",
                                "HYDDXB-20350310-AI123", "FZ1234567", "10 March 2035 for 2")],
])
def test_contacts_are_hidden_but_dates_and_prices_stay(text, kept):
    assert testlog.hide_contacts(text) == kept

def test_contacts_never_reach_the_log(conn, client):  # noqa: F811
    web = client(call("handoff_to_human", reason="Call 98765 43210", name="Asha", contact="asha@example.com"),
                 say("Someone will write to asha@example.com."))
    web.post("/api/chat", json={"text": "Write to asha@example.com or 98765 43210"})
    row = str(testlog.read(conn))
    assert "handoff_to_human" in row and not any(x in row for x in ("asha@", "43210", "Asha"))

def test_only_the_key_opens_the_log(client, monkeypatch):  # noqa: F811
    web = client(say("Hello"))
    web.post("/api/chat", json={"text": '=HYPERLINK("https://bad.example")'})

    def get(key, **params):
        return web.get("/api/log", params=params, headers={"Authorization": f"Bearer {key}"})

    monkeypatch.delenv("FAREZY_LOG_KEY", raising=False)
    assert get("").status_code == 404
    monkeypatch.setenv("FAREZY_LOG_KEY", "short")
    assert get("short").status_code == 404
    monkeypatch.setenv("FAREZY_LOG_KEY", KEY)
    assert get("wrong").status_code == web.get("/api/log").status_code == 401
    assert get(KEY).json()["rows"][0]["farezy_answered"] == "Hello"
    file = get(KEY, format="csv")
    assert file.headers["cache-control"] == "no-store" and file.content.startswith(b"\xef\xbb\xbf")
    assert "'=HYPERLINK" in file.text  # a spreadsheet must not run it
    assert 429 in [get("wrong").status_code for _ in range(10)]

def test_the_log_stays_small_and_cannot_break_a_chat(conn, client, lines, monkeypatch):  # noqa: F811
    monkeypatch.setattr(server, "LOG_LIMITS", ((60, 2, 2),))
    web = client(*[say("Hello")] * 4)
    for _ in range(3):
        web.post("/api/chat", json={"text": "Hi"})
    assert len(lines()) == 2
    conn.execute("UPDATE test_log SET at = at - interval '31 days'")
    testlog.save(lambda: nullcontext(conn), {"kind": "speak", "outcome": "ok", "seconds": 1})
    assert [x["kind"] for x in lines()] == ["speak"]

    def broken():
        raise RuntimeError("no database")
    testlog.save(broken, {"kind": "chat"})
