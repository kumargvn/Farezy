"""The test log: one row for each message, recording and spoken answer, so tests can be studied afterwards.

It says what was heard, what Farezy did about it, what came back and how long each part took. Rows live in the
database, because Render's free servers lose their files when they restart. Email addresses and phone numbers are
hidden before a row is saved. A name inside a sentence cannot be recognized reliably, so names can remain.
"""

import csv
import io
import logging
import re
from collections.abc import Callable
from datetime import timezone

import psycopg
from psycopg.types.json import Jsonb

from .models import remove_card_numbers

log = logging.getLogger(__name__)

KEEP_DAYS = 30  # as long as the chats themselves
MOST_ROWS = 2000  # for one download, newest first
MAX_TEXT = 4000  # characters

_EMAIL = re.compile(r"[^\s@<>,;:()]+@[^\s@<>,;:()]+\.[^\s@<>,;:()]+")
# Dates such as 2027-01-15 or 15/01/2027 and amounts such as 13500.00 are kept. Other runs of 7 to 15 digits are phone numbers.
_KEPT_OR_PHONE = re.compile(
    r"(?P<kept>(?<!\d)(?:\d{4}(?P<a>[-/.])\d{1,2}(?P=a)\d{1,2}|\d{1,2}(?P<b>[-/. ])\d{1,2}(?P=b)\d{4}|\d+\.\d{1,2})(?!\d))"
    r"|\+?(?<![\w\-])\d(?:[\s().\-]{0,2}\d){6,14}(?!\d)")


def hide_contacts(text: str) -> str:
    """Replace email addresses and phone numbers. Dates and prices stay, because the log is about them."""
    text = _EMAIL.sub("[email hidden]", remove_card_numbers(text))
    return _KEPT_OR_PHONE.sub(lambda m: m[0] if m["kept"] else "[phone hidden]", text)


def _clean(value: object) -> object:
    """Hide contacts everywhere in a value, and remove what Postgres cannot store."""
    if isinstance(value, str):
        return hide_contacts(value.replace("\0", ""))[:MAX_TEXT]
    if isinstance(value, dict):
        return {k: "[hidden]" if k in ("name", "contact") and v else _clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


def _leg(flight: dict) -> str:
    stops = {0: "direct", 1: "1 stop"}.get(flight["stops"], f"{flight['stops']} stops")
    return f"{flight['origin']}-{flight['destination']} {flight['departs'][:16].replace('T', ' ')} {flight['airline']}, {stops}"


def summarize(result: object) -> dict:
    """The part of a tool's result that explains a test: the prices or the problem."""
    if isinstance(result, list):
        return {"found": len(result), "items": [f"{a['iata']} {a['city']}" for a in result]}
    if not isinstance(result, dict):
        return {}
    if "error" in result:
        return {k: result[k] for k in ("error", "message", "suggestions", "problems") if result.get(k)}
    kept = {k: result[k] for k in ("coverage", "closest_dates", "reference") if result.get(k)}
    if "options" in result:
        kept |= {"found": len(result["options"]), "items": [
            f"{o['currency']} {float(o['total_price']):,.0f}: " + " / ".join(_leg(leg) for leg in (o["outbound"], o["inbound"]) if leg)
            for o in result["options"]]}
    elif "dates" in result:
        kept |= {"found": len(result["dates"]), "items": [
            f"{result['currency']} {float(d['price_per_person']):,.0f}: {d['depart_date']}"
            + (f" to {d['return_date']}" if d["return_date"] else "") for d in result["dates"]]}
    elif "answers" in result:
        kept |= {"found": len(result["answers"]), "items": [a.get("question", "") for a in result["answers"]]}
    return kept


def save(connection: Callable[[], psycopg.Connection], row: dict) -> None:
    """Add one row and delete old ones. A problem here must never reach the traveler."""
    try:
        with connection() as conn:
            conn.execute("DELETE FROM test_log WHERE at < now() - %s * interval '1 day'", (KEEP_DAYS,))
            conn.execute(
                """INSERT INTO test_log (kind, chat_id, spoken, language, said, answer, outcome, problem, steps, seconds)
                   VALUES (%(kind)s, %(chat_id)s, %(spoken)s, %(language)s, %(said)s, %(answer)s, %(outcome)s,
                           %(problem)s, %(steps)s, %(seconds)s)""",
                {"chat_id": None, "spoken": None, "language": None, "said": None, "answer": None, "problem": None}
                | {k: _clean(v) if k in ("said", "answer", "problem") else v for k, v in row.items()}
                | {"steps": Jsonb(_clean(row.get("steps", [])))},
            )
    except Exception:
        log.exception("The test log could not be written")


def read(conn: psycopg.Connection, most: int = MOST_ROWS) -> list[dict]:
    """The latest rows, newest first."""
    return conn.execute("SELECT * FROM test_log ORDER BY at DESC, id DESC LIMIT %s", (most,)).fetchall()


# --- As a spreadsheet ---------------------------------------------------------------

COLUMNS = (
    "time_utc", "chat_id", "kind", "input", "language", "traveler_said", "farezy_answered", "outcome", "problem",
    "searches", "fares_found", "fares", "total_seconds", "ai_seconds", "tool_seconds", "other_seconds",
)


def _describe(step: dict) -> str:
    details = ", ".join(f"{k}={v}" for k, v in step["args"].items())
    result = step["result"]
    if "error" in result:
        problems = "; ".join(f"{p['field']}: {p['problem']}" for p in result.get("problems", []))
        outcome = ": ".join(filter(None, (result["error"], result.get("message"), problems)))
    else:
        outcome = f"{result['found']} found" if "found" in result else result.get("reference", "done")
        if result.get("coverage"):
            outcome += f" ({result['coverage']})"
    return f"{step['tool']}({details}) -> {outcome}"


def _line(row: dict) -> dict:
    tools = [s for s in row["steps"] if "tool" in s]
    fares = [s["result"] for s in tools if s["tool"] in ("search_fares", "cheapest_dates") and "error" not in s["result"]]
    ai = sum(s["seconds"] for s in row["steps"] if "tool" not in s)
    using_tools = sum(s["seconds"] for s in tools)
    chat = row["kind"] == "chat"
    held_back = "; ".join(f"Reply held back: {s['held_back']}" for s in row["steps"] if s.get("held_back"))
    return {
        "time_utc": f"{row['at'].astimezone(timezone.utc):%Y-%m-%d %H:%M:%S}", "chat_id": (row["chat_id"] or "")[:8],  # enough to group by, not to open the chat
        "kind": row["kind"],
        "input": ("spoken" if row["spoken"] else "typed") if chat else None, "language": row["language"],
        "traveler_said": row["said"], "farezy_answered": row["answer"], "outcome": row["outcome"],
        "problem": "\n".join(filter(None, (row["problem"], held_back))),
        "searches": "\n".join(map(_describe, tools)) or ("none" if chat else None),
        "fares_found": sum(f["found"] for f in fares) if fares else None,
        "fares": "\n".join(item for f in fares for item in f["items"]),
        "total_seconds": row["seconds"], "ai_seconds": round(ai, 2) if chat else None,
        "tool_seconds": round(using_tools, 2) if chat else None,
        "other_seconds": round(max(row["seconds"] - ai - using_tools, 0), 2) if chat else None,
    }


def _safe(value: object) -> object:
    """Spreadsheets run text that starts like a formula, and anyone can type one into the chat."""
    return "'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value


def to_csv(rows: list[dict]) -> str:
    """Rows as a file for Excel or Google Sheets. The first character tells Excel to expect Indian scripts."""
    file = io.StringIO(newline="")
    out = csv.DictWriter(file, COLUMNS)
    out.writeheader()
    out.writerows({k: _safe(v) for k, v in _line(row).items()} for row in rows)
    return "\ufeff" + file.getvalue()


def to_json(rows: list[dict]) -> list[dict]:
    """Rows for the log page, which shows the same words as the file."""
    return [_line(row) | {"at": row["at"].isoformat()} for row in rows]
