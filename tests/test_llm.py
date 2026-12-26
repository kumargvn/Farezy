"""The Gemini connection, against a local stand-in for Google's server."""

import base64
import io
import json
import wave
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest

from farezy.agent import TOOL_SPECS
from farezy.llm import Gemini, ModelError, load_model
from farezy.speech import GeminiSpeech

SIGNATURE = "c2lnbmF0dXJl-_8="  # base64 with the URL-safe characters the library writes


@pytest.fixture
def google():
    """Yields a model, the replies to give as (status, body), and the requests received."""
    replies, requests = [], []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            status, body = replies.pop(0)
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield Gemini("test-model", "test-key", f"http://127.0.0.1:{server.server_port}"), replies, requests
    finally:
        server.shutdown()
        server.server_close()


def answer(*parts, reason="STOP"):
    return 200, {"candidates": [{"content": {"role": "model", "parts": list(parts)}, "finishReason": reason}]}


def test_tool_call_goes_back_unchanged_with_its_result(google):
    model, replies, requests = google
    part = {"functionCall": {"id": "f1", "name": "nearby_airports", "args": {"city": "Dubai"}},
            "thoughtSignature": SIGNATURE}
    replies += [answer({"text": "Thinking", "thought": True}, part), answer({"text": "Sharjah is close."})]
    messages = [{"role": "user", "text": "Near Dubai?"}]
    first = model.generate("Be kind", messages, TOOL_SPECS)
    assert first["text"] == "" and first["calls"] == [{"id": "f1", "name": "nearby_airports", "args": {"city": "Dubai"}}]

    first = json.loads(json.dumps(first))  # as it comes back from the database
    result = {"id": "f1", "name": "nearby_airports", "result": [{"iata": "SHJ"}]}
    second = model.generate("Be kind", [*messages, first, {"role": "tool", "results": [result]}], TOOL_SPECS)
    assert second["text"] == "Sharjah is close."
    sent = requests[1]
    assert sent["systemInstruction"]["parts"][0]["text"] == "Be kind"
    assert sent["contents"][1]["parts"][1] == part
    assert sent["contents"][2] == {"role": "user", "parts": [{"functionResponse": {
        "id": "f1", "name": "nearby_airports", "response": {"result": [{"iata": "SHJ"}]}}}]}
    declared = sent["tools"][0]["functionDeclarations"]
    assert [d["name"] for d in declared] == [t["name"] for t in TOOL_SPECS]
    assert declared[0]["parameters_json_schema"] == TOOL_SPECS[0]["schema"]


@pytest.mark.parametrize("reply", [
    answer({"text": "Half an ans"}, reason="MAX_TOKENS"), answer(reason="SAFETY"),
    (200, {"promptFeedback": {"blockReason": "OTHER"}}),
])
def test_cut_off_or_blocked_answers_are_empty(google, reply):
    model, replies, _ = google
    replies.append(reply)
    assert model.generate("", [{"role": "user", "text": "Hi"}], TOOL_SPECS)["text"] == ""


def test_brief_outage_is_retried(google):
    model, replies, requests = google
    replies += [(503, {"error": {"code": 503}}), answer({"text": "Hello"})]
    assert model.generate("", [{"role": "user", "text": "Hi"}], TOOL_SPECS)["text"] == "Hello"
    assert len(requests) == 2


def test_refused_key_is_explained_without_details(google):
    model, replies, _ = google
    replies.append((400, {"error": {"code": 400, "message": "key test-key is bad"}}))
    with pytest.raises(ModelError, match="GEMINI_API_KEY") as error:
        model.generate("", [{"role": "user", "text": "Hi"}], TOOL_SPECS)
    assert "test-key" not in str(error.value)


def test_free_limit_is_explained_and_not_retried(google):
    model, replies, requests = google
    replies += [(429, {"error": {"code": 429}})]
    with pytest.raises(ModelError, match="wait a minute"):
        model.generate("", [{"role": "user", "text": "Hi"}], TOOL_SPECS)
    assert len(requests) == 1


def test_speech_goes_to_google_and_back(google):
    model, replies, requests = google
    speech = GeminiSpeech("test-key", model._client._api_client._http_options.base_url)
    sound = {"inlineData": {"mimeType": "audio/wav", "data": base64.b64encode(b"RIFF").decode()}}
    bare = {"inlineData": {"mimeType": "audio/L16;rate=24000", "data": base64.b64encode(b"\0\1").decode()}}
    limit = 429, {"error": {"code": 429, "message": "Quota exceeded"}}
    replies += [answer({"text": " దుబాయ్ \n"}), limit, answer(sound)]
    assert speech.transcribe(b"sound", "audio/webm", "te-IN") == "దుబాయ్"
    recording, config = requests[0]["contents"][0]["parts"][0], requests[0]["generationConfig"]
    assert base64.b64decode(recording["inlineData"]["data"]) == b"sound"
    assert config["audioTranscriptionConfig"]["language_codes"] == ["te-IN"]
    assert speech.speak("It costs **INR 8,200**.") == b"RIFF"  # from the second model
    assert requests[2]["contents"][0]["parts"][0]["text"] == "It costs INR 8,200."
    replies[:] = [limit, limit, answer(bare), *[limit] * 4]
    with wave.open(io.BytesIO(speech.speak("Hello"))) as wav:  # a model that sends no WAV header
        assert wav.readframes(9) == b"\0\1" and wav.getframerate() == 24_000
    with pytest.raises(ModelError) as raised:
        speech.speak("Hello")
    assert raised.value.limit_reached and not replies


def test_no_connection():
    with pytest.raises(ModelError, match="did not answer"):
        Gemini("m", "k", "http://127.0.0.1:9").generate("", [{"role": "user", "text": "Hi"}], [])


def test_settings_are_checked(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(ModelError, match=".env"):
        load_model()
    with pytest.raises(ModelError, match="FAREZY_MODEL"):
        load_model("nobody/model")
