"""Travelers who sign in with Google, and the profile that Farezy keeps for their next visit.

Signing in is optional. The page sends Google's signed token once, and gets a session token of our own.
Only a hash of that is stored, so a copy of the database cannot be used to sign in.
"""

import hashlib
import os
import secrets

import psycopg
from google.auth.exceptions import GoogleAuthError, TransportError
from google.auth.transport.requests import Request
from google.oauth2 import id_token
from pydantic import BaseModel

from .models import clean_contact, clean_name

# Made at https://console.cloud.google.com/auth/clients. It is public, because every page that offers the
# sign-in shows it. Without one, the page has no sign-in button.
GOOGLE_CLIENT_ID = ""
SESSION_DAYS = 90


class SignInError(Exception):
    """Google's token is missing, false or too old."""


class SignInUnavailable(Exception):
    """Signing in is not set up, or Google cannot be reached."""


class SignedOut(Exception):
    """The session has ended or never existed."""


class Profile(BaseModel):
    name: str
    contact: str
    home_airport: str | None = None
    home_city: str | None = None
    language: str | None = None


def google_client_id() -> str:
    """The setting of the same name wins, for anyone who runs their own copy."""
    return os.environ.get("GOOGLE_CLIENT_ID") or GOOGLE_CLIENT_ID


def verify_google(credential: str) -> dict:
    """Return what Google says about the person, after checking that it was said to this site."""
    client_id = google_client_id()
    if not client_id:
        raise SignInUnavailable("GOOGLE_CLIENT_ID is not set")
    try:
        # Checks the signature, the audience, the issuer and the time. An empty audience would accept any site's token.
        return id_token.verify_oauth2_token(credential, Request(), client_id, clock_skew_in_seconds=10)
    except TransportError as error:
        raise SignInUnavailable("Google's keys could not be loaded") from error
    except (ValueError, GoogleAuthError) as error:
        raise SignInError("Google did not confirm this sign-in") from error


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def sign_in(conn: psycopg.Connection, person: dict) -> tuple[str, Profile]:
    """Start a session. A first visit makes a profile, and later ones keep what the traveler saved."""
    try:
        name = clean_name(person.get("name", "").strip()[:200])
    except ValueError:
        name = "Traveler"
    try:
        contact = clean_contact(person.get("email", ""))
    except ValueError as error:
        raise SignInError("Google did not share an email address") from error
    token = secrets.token_urlsafe(32)
    with conn.transaction():
        # Google's "sub" never changes, but an email address can.
        conn.execute(
            "INSERT INTO travelers (id, name, contact) VALUES (%s, %s, %s) ON CONFLICT (id) DO NOTHING",
            (person["sub"], name, contact))
        conn.execute("DELETE FROM sessions WHERE expires_at < now()")
        conn.execute(
            "INSERT INTO sessions VALUES (%s, %s, now() + %s * interval '1 day')",
            (_hash(token), person["sub"], SESSION_DAYS))
    return token, get_profile(conn, token)


def _traveler(conn: psycopg.Connection, token: str) -> str:
    row = conn.execute(
        "SELECT traveler_id FROM sessions WHERE token_hash = %s AND expires_at > now()", (_hash(token),)).fetchone()
    if not row:
        raise SignedOut("Please sign in again")
    return row["traveler_id"]


def get_profile(conn: psycopg.Connection, token: str) -> Profile:
    return Profile(**conn.execute(
        """SELECT t.name, t.contact, t.home_airport, a.city AS home_city, t.language
           FROM travelers t LEFT JOIN airports a ON a.iata = t.home_airport WHERE t.id = %s""",
        (_traveler(conn, token),)).fetchone())


def save_profile(
    conn: psycopg.Connection, token: str, name: str, contact: str, home_airport: str | None, language: str | None,
) -> Profile:
    """An airport that is not in the database is refused with psycopg's ForeignKeyViolation."""
    with conn.transaction():
        conn.execute(
            """UPDATE travelers SET name = %s, contact = %s, home_airport = %s, language = %s, updated_at = now()
               WHERE id = %s""", (name, contact, home_airport, language, _traveler(conn, token)))
    return get_profile(conn, token)


def sign_out(conn: psycopg.Connection, token: str) -> None:
    conn.execute("DELETE FROM sessions WHERE token_hash = %s", (_hash(token),))


def delete_profile(conn: psycopg.Connection, token: str) -> None:
    """Delete the profile and end its sessions on every device. Booking requests stay with the human agents."""
    conn.execute("DELETE FROM travelers WHERE id = %s", (_traveler(conn, token),))
