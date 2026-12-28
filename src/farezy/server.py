"""The web chat: answers messages, and listens or speaks for browsers that cannot. Each visitor has limits.

Settings, from the environment:
    FAREZY_ORIGINS    sites whose pages may call this server, separated by commas
    FAREZY_IP_HEADER  the header in which the hosting service puts the visitor's address. Set it only if
                      the service always overwrites that header, or visitors can fake it to avoid the limit.
    FAREZY_LOG_KEY    the password of the test log. The log is written without it, but nobody can open it here.
"""

import hmac
import ipaddress
import json
import logging
import os
import time
from collections import deque
from collections.abc import Callable
from functools import cache
from threading import Lock
from typing import Annotated, Literal

import psycopg
from fastapi import BackgroundTasks, Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import testlog
from .agent import FALLBACK, MAX_MESSAGE, Agent, ChatError, ChatNotFound, Reply, last_answer
from .db import connect
from .llm import ChatModel, ModelError, load_model
from .speech import Speech, load_speech

log = logging.getLogger(__name__)

# (who, period, messages). Testers in one office share an address, so these leave room for a few people.
# Google's free tier allows about 15 model calls a minute in all, and one message usually takes 1 to 3.
LIMITS = (("visitor", "minute", 8), ("visitor", "day", 150), ("everyone", "day", 500))
# (seconds, for each visitor, for everyone). Within the free limits for speech, which are separate from the chat's.
LISTEN_LIMITS = ((60, 8, 20), (86_400, 80, 250))  # some recordings are sent to Google twice
SPEAK_LIMITS = ((60, 8, 15), (86_400, 60, 200))  # Azure alone allows 20 a minute
LOG_LIMITS = ((60, 30, 60), (86_400, 1000, 1500))  # rows written, so that nobody can fill the free database
LOG_KEY_LIMITS = ((60, 10, 30),)  # tries to open the log
SHORTEST_LOG_KEY = 16
MAX_BODY = 16_000  # bytes, enough for the longest message in any script
MAX_RECORDING = 1_000_000  # bytes. The page stops after 30 seconds, which is about 200 KB
RECORDINGS = ("audio/webm", "audio/mp4", "audio/ogg")
Language = Literal["en-IN", "hi-IN", "te-IN", "ta-IN", "kn-IN", "ml-IN", "mr-IN"]  # as in web/languages.js
SITE_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
}


class ChatMessage(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_MESSAGE)
    chat_id: str | None = Field(None, max_length=64)
    spoken: bool = False
    lang: Language | None = None  # the language that was spoken


class ChatReply(Reply):
    chat_id: str


class SpeakRequest(BaseModel):
    """Only the last answer of a chat can be read aloud, so the free allowance cannot be spent on other text."""
    chat_id: str = Field(max_length=64)
    lang: Language = "en-IN"


async def _recording(request: Request) -> bytes:
    return await request.body()


Code = Literal["too_many_messages", "ai_limit", "speech_limit", "ai_unavailable", "chat_not_found", "bad_message", "unavailable",
               "log_off", "wrong_key"]


def _error(status: int, code: Code, message: str) -> JSONResponse:
    """The page translates the code. The message is for people reading the response."""
    return JSONResponse({"error": code, "message": message}, status_code=status)


def _outcome(response: object) -> str:
    return json.loads(response.body)["error"] if isinstance(response, JSONResponse) else "ok"


def _visitor(request: Request) -> str:
    header = os.environ.get("FAREZY_IP_HEADER")
    text = (header and request.headers.get(header)) or (request.client.host if request.client else "")
    try:
        address = ipaddress.ip_address(text.strip())
    except ValueError:
        return "unknown"
    if address.version == 6:  # one home or phone has a whole /64
        return str(ipaddress.ip_network((address, 64), strict=False))
    return str(address)


def over_limit(conn: psycopg.Connection, visitor: str) -> bool:
    """Count one message and say whether it is over a limit. A refused message does not use up the shared limit."""
    conn.execute("DELETE FROM message_counts WHERE started < now() - interval '1 day'")
    for who, period, most in LIMITS:
        count = conn.execute(
            """INSERT INTO message_counts VALUES (%s, %s, date_trunc(%s, now()), 1)
               ON CONFLICT (visitor, period, started) DO UPDATE SET count = message_counts.count + 1
               RETURNING count""",
            (visitor if who == "visitor" else who, period, period),
        ).fetchone()["count"]
        if count > most:
            log.warning("Message limit reached: %s messages a %s for %s", most, period, who)
            return True
    return False


class Allowance:
    """Counts uses in memory, because asking the database would slow down every spoken sentence.

    A restart clears the counts. Google's own free limit still applies then.
    """

    def __init__(self, limits: tuple[tuple[int, int, int], ...]):
        self._limits = limits
        self._uses: deque[tuple[float, str]] = deque()
        self._lock = Lock()

    def use(self, visitor: str) -> bool:
        """Count one use, or return False if it would be over a limit."""
        with self._lock:
            now = time.monotonic()
            while self._uses and now - self._uses[0][0] >= max(seconds for seconds, _, _ in self._limits):
                self._uses.popleft()
            for seconds, each, everyone in self._limits:
                recent = [who for when, who in self._uses if now - when < seconds]
                if len(recent) >= everyone or recent.count(visitor) >= each:
                    return False
            self._uses.append((now, visitor))
            return True


def _model_problem(error: ModelError, limit: Code) -> JSONResponse:
    log.warning("AI model: %s", error)  # may name settings, so visitors do not see it
    if error.limit_reached:
        return _error(503, limit, "The AI limit is reached for now")
    return _error(503, "ai_unavailable", "The AI service is not available")


def create_app(
    model: Callable[[], ChatModel] = cache(load_model),
    speech: Callable[[], Speech] = cache(load_speech),
    connection: Callable[[], psycopg.Connection] = connect,
    web: str | None = None,
) -> FastAPI:
    app = FastAPI(title="Farezy", docs_url=None, redoc_url=None, openapi_url=None)
    listening, speaking = Allowance(LISTEN_LIMITS), Allowance(SPEAK_LIMITS)
    logging_rows, opening_log = Allowance(LOG_LIMITS), Allowance(LOG_KEY_LIMITS)

    def note(later: BackgroundTasks, request: Request, started: float, response: object, **row) -> None:
        """Write to the test log after the answer is sent, so the traveler does not wait for it."""
        if logging_rows.use(_visitor(request)):
            row.setdefault("outcome", _outcome(response))
            later.add_task(testlog.save, connection, row | {"seconds": round(time.monotonic() - started, 2)})

    @app.middleware("http")
    async def check_request(request: Request, call_next):
        if request.method == "POST":
            size = request.headers.get("content-length", "")
            most = MAX_RECORDING if request.url.path == "/api/listen" else MAX_BODY
            if not size.isdecimal() or int(size) > most:
                return _error(413, "bad_message", "The message is too long")
        response = await call_next(request)
        response.headers.update(SITE_HEADERS)
        return response

    # Added last so that it also covers the refusal above.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in os.environ.get("FAREZY_ORIGINS", "").split(",") if o.strip()],
        allow_methods=["GET", "POST"], allow_headers=["Content-Type"],
    )

    @app.get("/api/health")
    def health() -> dict:
        return {"ok": True}

    @app.post("/api/chat", response_model=ChatReply)
    def chat(message: ChatMessage, request: Request, later: BackgroundTasks):
        started = time.monotonic()
        agent, problem = None, None
        try:
            with connection() as conn:
                if over_limit(conn, _visitor(request)):
                    response = _error(429, "too_many_messages", "Too many messages. Please wait a while")
                else:
                    agent = Agent(conn, model(), message.chat_id)
                    reply = agent.reply(message.text, spoken=message.spoken, cards=True, language=message.lang)
                    response = ChatReply(chat_id=agent.chat_id, **dict(reply))
        except ChatNotFound as error:
            response = _error(404, "chat_not_found", str(error))
        except ChatError as error:
            response = _error(400, "bad_message", str(error))
        except ModelError as error:
            response, problem = _model_problem(error, "ai_limit"), str(error)
        except Exception as error:  # the database, or a mistake in our own code, which the test log should show
            log.exception("The chat failed")
            response, problem = _error(503, "unavailable", "Farezy is not available"), f"{type(error).__name__}: {error}"
        answer = response.text if isinstance(response, ChatReply) else None
        note(later, request, started, response, kind="chat", chat_id=agent.chat_id if agent else message.chat_id,
             spoken=message.spoken, language=message.lang, said=message.text, answer=answer, problem=problem,
             steps=agent.steps if agent else [], **({"outcome": "fallback"} if answer == FALLBACK else {}))
        return response

    @app.post("/api/listen")
    def listen(
        lang: Language | Literal["auto"], recording: Annotated[bytes, Depends(_recording)], request: Request,
        later: BackgroundTasks, current: Language | None = None,
    ):
        """Turn a recording into text, and with "auto" say which language it is in. The recording is not stored here."""
        started = time.monotonic()
        heard, problem, outcome = None, None, {}
        media_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if media_type not in RECORDINGS or not recording:
            return _error(400, "bad_message", "This is not a recording that can be read")
        if not listening.use(_visitor(request)):
            response = _error(429, "speech_limit", "The free speech limit is reached for now")
        else:
            try:
                heard = speech().transcribe(recording, media_type, None if lang == "auto" else lang, current)
                response = {"text": heard.text, "lang": heard.language}
                outcome = {} if heard.text else {"outcome": "nothing_heard"}
            except ModelError as error:
                response, problem = _model_problem(error, "speech_limit"), str(error)
        note(later, request, started, response, kind="listen", language=heard.language if heard else None,
             said=heard.text if heard else None, problem=problem, **outcome)
        return response

    @app.post("/api/speak", response_class=Response)
    def speak(wanted: SpeakRequest, request: Request, later: BackgroundTasks):
        """Read the last answer of a chat aloud."""
        started = time.monotonic()
        problem = None
        if not speaking.use(_visitor(request)):
            response = _error(429, "speech_limit", "The free speech limit is reached for now")
        else:
            try:
                with connection() as conn:
                    text = last_answer(conn, wanted.chat_id)
                sound = speech().speak(text, wanted.lang)
                response = Response(sound.data, media_type=sound.media_type)
            except ChatNotFound as error:
                response = _error(404, "chat_not_found", str(error))
            except ModelError as error:
                response, problem = _model_problem(error, "speech_limit"), str(error)
            except psycopg.Error as error:
                log.exception("Database problem")
                response, problem = _error(503, "unavailable", "Farezy is not available"), type(error).__name__
        note(later, request, started, response, kind="speak", chat_id=wanted.chat_id, language=wanted.lang, problem=problem)
        return response

    @app.get("/api/log")
    def read_log(request: Request, format: Literal["json", "csv"] = "json"):
        """The test log, for whoever has its key. The key comes in a header, so it stays out of addresses and server logs."""
        key = os.environ.get("FAREZY_LOG_KEY", "").strip()
        if len(key) < SHORTEST_LOG_KEY:
            return _error(404, "log_off", f"Set FAREZY_LOG_KEY to at least {SHORTEST_LOG_KEY} characters to open the log")
        if not opening_log.use(_visitor(request)):
            return _error(429, "too_many_messages", "Too many tries. Please wait a minute")
        given = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        if not hmac.compare_digest(given.encode(), key.encode()):
            return _error(401, "wrong_key", "That key is not right")
        try:
            with connection() as conn:
                rows = testlog.read(conn)
        except psycopg.Error:
            log.exception("Database problem")
            return _error(503, "unavailable", "Farezy is not available")
        private = {"Cache-Control": "no-store"}
        if format == "csv":
            return Response(testlog.to_csv(rows), media_type="text/csv; charset=utf-8", headers=private)
        return JSONResponse({"rows": testlog.to_json(rows), "keep_days": testlog.KEEP_DAYS}, headers=private)

    if web:
        app.mount("/", StaticFiles(directory=web, html=True))
    return app
