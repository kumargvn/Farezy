"""The web chat, with a scripted model and the test database."""

from contextlib import nullcontext

import pytest
from fastapi.testclient import TestClient

from farezy import server
from farezy.agent import SPOKEN
from farezy.llm import ModelError
from farezy.seed import seed_if_needed
from farezy.speech import Heard, Sound
from test_agent import SEARCH, Script, call, count, say

PAGE = "https://farezy.example"


@pytest.fixture
def client(conn, monkeypatch):
    monkeypatch.setenv("FAREZY_ORIGINS", PAGE)
    monkeypatch.setenv("FAREZY_IP_HEADER", "X-Visitor")

    def make(*turns):
        script = Script(*turns)
        app = server.create_app(model=lambda: script, connection=lambda: nullcontext(conn))
        made = TestClient(app, headers={"Origin": PAGE, "X-Visitor": "203.0.113.5"})
        made.script = script
        return made
    return make


def test_chat_continues_and_returns_the_options(client, add_fare):
    add_fare("HYD", "DXB", "2035-03-10", 13500)
    web = client(call("search_fares", **SEARCH), say("INR 13,500, direct."), say("You're welcome."))
    first = web.post("/api/chat", json={"text": "Hyderabad to Dubai, 10 March 2035"})
    assert first.status_code == 200 and first.headers["access-control-allow-origin"] == PAGE
    body = first.json()
    assert [o["outbound"]["origin"] for o in body["options"]] == ["HYD"]
    second = web.post("/api/chat", json={"text": "Thanks", "chat_id": body["chat_id"]}).json()
    assert second["chat_id"] == body["chat_id"] and second["options"] == []
    assert web.script.sent[-1][0]["text"].startswith("Hyderabad")


@pytest.mark.parametrize("spoken", [True, False])
def test_spoken_messages_ask_for_a_short_reply(client, spoken):
    web = client(say("Hello"))
    seen = []
    generate = web.script.generate
    web.script.generate = lambda system, *rest: seen.append(system) or generate(system, *rest)
    web.post("/api/chat", json={"text": "Hi", "spoken": spoken, "lang": "ta-IN"})
    assert (SPOKEN in seen[0]) == ("reply in Tamil" in seen[0]) == spoken


def test_each_visitor_has_a_limit(client, conn, monkeypatch):
    monkeypatch.setattr(server, "LIMITS", (("visitor", "day", 2), ("everyone", "day", 3)))
    web = client(*[say("Hello")] * 3)

    def send(visitor):
        response = web.post("/api/chat", json={"text": "Hi"}, headers={"X-Visitor": visitor})
        return response.json().get("error", "ok")

    assert [send("2001:db8::1"), send("2001:db8::2"), send("2001:db8::3")] == ["ok", "ok", "too_many_messages"]
    assert [send("203.0.113.9"), send("203.0.113.9")] == ["ok", "too_many_messages"]
    conn.execute("UPDATE message_counts SET started = started - interval '2 days'")
    web.script.turns = [say("Hello")]
    assert send("2001:db8::1") == "ok"
    assert count(conn, "message_counts") == 2


@pytest.mark.parametrize("turn,code", [
    (ModelError("Check GEMINI_API_KEY"), "ai_unavailable"), (ModelError("Wait", limit_reached=True), "ai_limit"),
])
def test_ai_problems_do_not_show_settings(client, turn, code):
    response = client(turn).post("/api/chat", json={"text": "Hi"})
    assert response.status_code == 503 and response.json()["error"] == code
    assert "GEMINI" not in response.text


class FakeSpeech:
    def __init__(self, problem=None):
        self.problem, self.asked = problem, []

    def _answer(self, answer, *asked):
        self.asked.append(asked)
        if self.problem:
            raise self.problem
        return answer

    def transcribe(self, *asked):
        return self._answer(Heard("దుబాయ్", "te-IN"), *asked)

    def speak(self, *asked):
        return self._answer(Sound(b"ID3", "audio/mpeg"), *asked)


@pytest.fixture
def spoken(conn, client):
    """Yields a page connected to a chat whose last answer is "Hello", the chat's id and the speech service."""
    chat_id = client(say("Hello")).post("/api/chat", json={"text": "Hi"}).json()["chat_id"]
    speech = FakeSpeech()
    app = server.create_app(speech=lambda: speech, connection=lambda: nullcontext(conn))
    return TestClient(app, headers={"Origin": PAGE}), chat_id, speech


def record(web, visitor="203.0.113.5", lang="te-IN", content=b"sound" * 10_000, media_type="audio/webm;codecs=opus"):
    return web.post(f"/api/listen?lang={lang}", content=content,
                    headers={"Content-Type": media_type, "X-Visitor": visitor})


def test_recordings_become_text_and_answers_become_sound(spoken):
    web, chat_id, speech = spoken
    heard = record(web)
    assert heard.json() == {"text": "దుబాయ్", "lang": "te-IN"} and heard.headers["access-control-allow-origin"] == PAGE
    sound = web.post("/api/speak", json={"chat_id": chat_id, "lang": "te-IN"})
    assert sound.content == b"ID3" and sound.headers["content-type"] == "audio/mpeg"
    assert speech.asked == [(b"sound" * 10_000, "audio/webm", "te-IN", None), ("Hello", "te-IN")]
    record(web, lang="auto&current=mr-IN")
    assert speech.asked[-1][2:] == (None, "mr-IN")


def test_speech_service_only_gets_what_the_page_sends(spoken):
    web, _, speech = spoken
    assert record(web, content=b"x" * (server.MAX_RECORDING + 1)).status_code == 413
    assert record(web, content=b"").status_code == record(web, media_type="text/html").status_code == 400
    assert record(web, lang="xx").status_code == 422
    assert web.post("/api/speak", json={"chat_id": "other"}).json()["error"] == "chat_not_found"
    assert web.post("/api/speak", json={"text": "Say this"}).status_code == 422
    assert speech.asked == []


def test_speech_stays_within_the_free_limit(spoken):
    web, chat_id, speech = spoken
    for visitor, sent in (("203.0.113.5", 8), ("203.0.113.6", 8), ("203.0.113.8", 4)):
        assert [record(web, visitor).status_code for _ in range(sent)] == [200] * sent
    assert record(web, "203.0.113.7").json()["error"] == "speech_limit" and len(speech.asked) == 20
    speech.problem = ModelError("used up", limit_reached=True)
    refused = web.post("/api/speak", json={"chat_id": chat_id})
    assert refused.status_code == 503 and refused.json()["error"] == "speech_limit"


def test_bad_requests_are_refused(client):
    web = client()
    assert web.post("/api/chat", json={"text": "Hi", "chat_id": "nope"}).json()["error"] == "chat_not_found"
    assert web.post("/api/chat", json={"text": " "}).json()["error"] == "bad_message"
    assert web.post("/api/chat", json={"text": "x" * 20_000}).status_code == 413
    assert "access-control-allow-origin" not in web.post(
        "/api/chat", json={"text": " "}, headers={"Origin": "https://other.example"}).headers
    assert web.script.sent == []


def test_web_page_is_served_with_the_chat(tmp_path):
    (tmp_path / "index.html").write_text("<h1>Farezy</h1>")
    web = TestClient(server.create_app(web=str(tmp_path)))
    assert "Farezy" in web.get("/").text and web.get("/api/health").json() == {"ok": True}
    assert "default-src 'self'" in web.get("/").headers["content-security-policy"]


def test_sample_fares_load_only_when_needed(conn):
    assert seed_if_needed(conn) > 0
    assert seed_if_needed(conn) == 0
    conn.execute("DELETE FROM fares WHERE depart_date > current_date + 250")
    assert seed_if_needed(conn) > 0
