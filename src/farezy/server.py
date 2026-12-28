"""The web chat: answers messages, listens or speaks for browsers that cannot, and keeps profiles. Each visitor has limits.

Settings, from the environment:
    FAREZY_ORIGINS    sites whose pages may call this server, separated by commas
    FAREZY_IP_HEADER  the header in which the hosting service puts the visitor's address. Set it only if
                      the service always overwrites that header, or visitors can fake it to avoid the limit.
"""

import ipaddress
import logging
import os
import time
from collections import deque
from collections.abc import Callable
from functools import cache
from threading import Lock
from typing import Annotated, Literal

import psycopg
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import accounts
from .agent import MAX_MESSAGE, Agent, ChatError, ChatNotFound, Reply, last_answer
from .db import connect
from .llm import ChatModel, ModelError, load_model
from .models import Text, clean_contact, clean_name
from .speech import Speech, load_speech

log = logging.getLogger(__name__)

# (who, period, messages). Testers in one office share an address, so these leave room for a few people.
# Google's free tier allows about 15 model calls a minute in all, and one message usually takes 1 to 3.
LIMITS = (("visitor", "minute", 8), ("visitor", "day", 150), ("everyone", "day", 500))
# (seconds, for each visitor, for everyone). Within the free limits for speech, which are separate from the chat's.
LISTEN_LIMITS = ((60, 8, 20), (86_400, 80, 250))  # some recordings are sent to Google twice
SPEAK_LIMITS = ((60, 8, 15), (86_400, 60, 200))  # Azure alone allows 20 a minute
SIGN_IN_LIMITS = ((60, 10, 60),)
MAX_BODY = 16_000  # bytes, enough for the longest message in any script
MAX_RECORDING = 1_000_000  # bytes. The page stops after 30 seconds, which is about 200 KB
RECORDINGS = ("audio/webm", "audio/mp4", "audio/ogg")
Language = Literal["en-IN", "hi-IN", "te-IN", "ta-IN", "kn-IN", "ml-IN", "mr-IN"]  # as in web/languages.js
SITE_HEADERS = {
    # The Google addresses, inline styles and data images are for Google's sign-in button. netlify.toml has the same list.
    "Content-Security-Policy": "default-src 'self'; script-src 'self' https://accounts.google.com/gsi/client; "
                               "style-src 'self' 'unsafe-inline' https://accounts.google.com/gsi/style; "
                               "frame-src https://accounts.google.com/gsi/; img-src 'self' data:; "
                               "connect-src 'self' https://accounts.google.com/gsi/; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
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


class SignIn(BaseModel):
    credential: str = Field(min_length=1, max_length=8000)


class ProfileChanges(BaseModel):
    name: Text
    contact: str = Field(max_length=254)
    home_airport: str | None = Field(None, pattern="^[A-Z]{3}$")
    language: Language | None = None

    _contact = field_validator("contact")(clean_contact)
    _name = field_validator("name")(clean_name)


class SignedIn(BaseModel):
    token: str
    profile: accounts.Profile


def _session(request: Request) -> str | None:
    """The session token that the page sent, if any."""
    kind, _, token = request.headers.get("authorization", "").partition(" ")
    return token.strip() or None if kind.lower() == "bearer" else None


def _needed_session(request: Request) -> str:
    if token := _session(request):
        return token
    raise accounts.SignedOut("Please sign in")


Session = Annotated[str, Depends(_needed_session)]


async def _recording(request: Request) -> bytes:
    return await request.body()


Code = Literal["too_many_messages", "ai_limit", "speech_limit", "ai_unavailable", "chat_not_found", "bad_message", "unavailable",
               "signed_out", "sign_in_failed", "sign_in_unavailable", "bad_profile"]


def _error(status: int, code: Code, message: str) -> JSONResponse:
    """The page translates the code. The message is for people reading the response."""
    return JSONResponse({"error": code, "message": message}, status_code=status)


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
    verify: Callable[[str], dict] = accounts.verify_google,
    web: str | None = None,
) -> FastAPI:
    app = FastAPI(title="Farezy", docs_url=None, redoc_url=None, openapi_url=None)
    listening, speaking = Allowance(LISTEN_LIMITS), Allowance(SPEAK_LIMITS)
    signing_in = Allowance(SIGN_IN_LIMITS)

    @app.middleware("http")
    async def check_request(request: Request, call_next):
        if request.method in ("POST", "PUT"):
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
        allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["Content-Type", "Authorization"],
    )

    @app.exception_handler(accounts.SignedOut)
    def signed_out(_: Request, error: accounts.SignedOut) -> JSONResponse:
        return _error(401, "signed_out", str(error))

    @app.exception_handler(psycopg.Error)
    def database_problem(_: Request, error: psycopg.Error) -> JSONResponse:
        log.error("Database problem", exc_info=error)
        return _error(503, "unavailable", "Farezy is not available")

    @app.get("/api/health")
    def health() -> dict:
        return {"ok": True}

    @app.post("/api/chat", response_model=ChatReply)
    def chat(message: ChatMessage, request: Request):
        try:
            with connection() as conn:
                if over_limit(conn, _visitor(request)):
                    return _error(429, "too_many_messages", "Too many messages. Please wait a while")
                session = _session(request)
                profile = accounts.get_profile(conn, session) if session else None
                agent = Agent(conn, model(), message.chat_id, profile)
                reply = agent.reply(message.text, spoken=message.spoken, cards=True, language=message.lang)
                return ChatReply(chat_id=agent.chat_id, **dict(reply))
        except ChatNotFound as error:
            return _error(404, "chat_not_found", str(error))
        except ChatError as error:
            return _error(400, "bad_message", str(error))
        except ModelError as error:
            return _model_problem(error, "ai_limit")
        except psycopg.Error:
            log.exception("Database problem")
            return _error(503, "unavailable", "Farezy is not available")

    @app.post("/api/listen")
    def listen(
        lang: Language | Literal["auto"], recording: Annotated[bytes, Depends(_recording)], request: Request,
        current: Language | None = None,
    ):
        """Turn a recording into text, and with "auto" say which language it is in. It is not stored here."""
        media_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if media_type not in RECORDINGS or not recording:
            return _error(400, "bad_message", "This is not a recording that can be read")
        if not listening.use(_visitor(request)):
            return _error(429, "speech_limit", "The free speech limit is reached for now")
        try:
            heard = speech().transcribe(recording, media_type, None if lang == "auto" else lang, current)
            return {"text": heard.text, "lang": heard.language}
        except ModelError as error:
            return _model_problem(error, "speech_limit")

    @app.post("/api/speak", response_class=Response)
    def speak(wanted: SpeakRequest, request: Request):
        """Read the last answer of a chat aloud."""
        if not speaking.use(_visitor(request)):
            return _error(429, "speech_limit", "The free speech limit is reached for now")
        try:
            with connection() as conn:
                text = last_answer(conn, wanted.chat_id)
            sound = speech().speak(text, wanted.lang)
            return Response(sound.data, media_type=sound.media_type)
        except ChatNotFound as error:
            return _error(404, "chat_not_found", str(error))
        except ModelError as error:
            return _model_problem(error, "speech_limit")
        except psycopg.Error:
            log.exception("Database problem")
            return _error(503, "unavailable", "Farezy is not available")

    @app.post("/api/sign-in", response_model=SignedIn)
    def sign_in(wanted: SignIn, request: Request):
        """Exchange Google's token for a session."""
        if not signing_in.use(_visitor(request)):
            return _error(429, "too_many_messages", "Too many tries. Please wait a minute")
        try:
            person = verify(wanted.credential)
            with connection() as conn:
                token, profile = accounts.sign_in(conn, person)
        except accounts.SignInError as error:
            return _error(401, "sign_in_failed", str(error))
        except accounts.SignInUnavailable as error:
            log.warning("Sign-in: %s", error)
            return _error(503, "sign_in_unavailable", "Signing in is not available")
        return SignedIn(token=token, profile=profile)

    @app.post("/api/sign-out", status_code=204)
    def sign_out(session: Session) -> None:
        with connection() as conn:
            accounts.sign_out(conn, session)

    @app.get("/api/profile")
    def read_profile(session: Session) -> accounts.Profile:
        with connection() as conn:
            return accounts.get_profile(conn, session)

    @app.put("/api/profile", response_model=accounts.Profile)
    def change_profile(changes: ProfileChanges, session: Session):
        try:
            with connection() as conn:
                return accounts.save_profile(conn, session, **changes.model_dump())
        except psycopg.errors.ForeignKeyViolation:
            return _error(400, "bad_profile", "That airport is not known")

    @app.delete("/api/profile", status_code=204)
    def delete_profile(session: Session) -> None:
        with connection() as conn:
            accounts.delete_profile(conn, session)

    if web:
        app.mount("/", StaticFiles(directory=web, html=True))
    return app
