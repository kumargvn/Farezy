"""The web chat: one endpoint that answers a message, with a limit on how many each visitor sends.

Settings, from the environment:
    FAREZY_ORIGINS    sites whose pages may call this server, separated by commas
    FAREZY_IP_HEADER  the header in which the hosting service puts the visitor's address. Set it only if
                      the service always overwrites that header, or visitors can fake it to avoid the limit.
"""

import ipaddress
import logging
import os
from collections.abc import Callable
from functools import cache
from typing import Literal

import psycopg
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .agent import MAX_MESSAGE, Agent, ChatError, ChatNotFound, Reply
from .db import connect
from .llm import ChatModel, ModelError, load_model

log = logging.getLogger(__name__)

# (who, period, messages). Testers in one office share an address, so these leave room for a few people.
# Google's free tier allows about 15 model calls a minute in all, and one message usually takes 1 to 3.
LIMITS = (("visitor", "minute", 8), ("visitor", "day", 150), ("everyone", "day", 500))
MAX_BODY = 16_000  # bytes, enough for the longest message in any script
SITE_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
}


class ChatMessage(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_MESSAGE)
    chat_id: str | None = Field(None, max_length=64)
    spoken: bool = False


class ChatReply(Reply):
    chat_id: str


Code = Literal["too_many_messages", "ai_limit", "ai_unavailable", "chat_not_found", "bad_message", "unavailable"]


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


def create_app(
    model: Callable[[], ChatModel] = cache(load_model),
    connection: Callable[[], psycopg.Connection] = connect,
    web: str | None = None,
) -> FastAPI:
    app = FastAPI(title="Farezy", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def check_request(request: Request, call_next):
        if request.method == "POST":
            size = request.headers.get("content-length", "")
            if not size.isdecimal() or int(size) > MAX_BODY:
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
    def chat(message: ChatMessage, request: Request):
        try:
            with connection() as conn:
                if over_limit(conn, _visitor(request)):
                    return _error(429, "too_many_messages", "Too many messages. Please wait a while")
                agent = Agent(conn, model(), message.chat_id)
                reply = agent.reply(message.text, message.spoken)
                return ChatReply(chat_id=agent.chat_id, **dict(reply))
        except ChatNotFound as error:
            return _error(404, "chat_not_found", str(error))
        except ChatError as error:
            return _error(400, "bad_message", str(error))
        except ModelError as error:
            log.warning("AI model: %s", error)  # may name settings, so visitors do not see it
            if error.limit_reached:
                return _error(503, "ai_limit", "The AI limit is reached for now")
            return _error(503, "ai_unavailable", "The AI service is not available")
        except psycopg.Error:
            log.exception("Database problem")
            return _error(503, "unavailable", "Farezy is not available")

    if web:
        app.mount("/", StaticFiles(directory=web, html=True))
    return app
