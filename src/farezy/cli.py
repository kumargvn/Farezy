"""Chat with Farezy or try its tools from a terminal. Run `farezy --help`."""

import argparse
import sys

from dotenv import find_dotenv, load_dotenv
from pydantic import ValidationError

from . import testlog, tools
from .agent import Agent, ChatError
from .db import connect
from .llm import ModelError, load_model
from .models import CheapestDates, FareSearch, Option
from .seed import seed, seed_if_needed


def show(option: Option) -> None:
    print(f"\n{option.currency} {option.total_price:,.0f} total"
          + (f"  (saves {option.saving:,.0f})" if option.saving else "")
          + ("  TEST PRICE, NOT REAL" if option.is_sample else "")
          + (f"  converted from {option.converted_from}" if option.converted_from else ""))
    for leg in filter(None, (option.outbound, option.inbound)):
        print(f"  {leg.origin} {leg.departs:%a %d %b %Y %H:%M} to {leg.destination} {leg.arrives:%a %d %b %H:%M}, "
              f"{leg.duration_minutes // 60}h{leg.duration_minutes % 60:02}, {leg.airline}")
    for note in option.trade_offs:
        print(f"  - {note}")
    print(f"  id: {option.itinerary_id}")


def chat(conn, chat_id: str | None) -> None:
    agent = Agent(conn, load_model(), chat_id)
    print("Farezy: Hello! I'm Farezy, an AI assistant for low-cost flights. Where would you like to go?")
    print("Write in any language. Never type card details. Type 'exit' to stop.")
    print("Prices are not real, even where the airline is.")
    while True:
        try:
            text = input("\nYou: ").strip()
        except (EOFError, KeyboardInterrupt):
            text = "exit"
        if text.casefold() in ("exit", "quit"):
            break
        if not text:
            continue
        try:
            reply = agent.reply(text)
        except (ChatError, ModelError) as error:
            print(f"\n{error}")
            continue
        print(f"\nFarezy: {reply.text}")
        if reply.booking:
            print(f"\n[Request {reply.booking.reference} saved. {reply.booking.notice}]")
        if reply.handoff:
            print(f"\n[Handoff {reply.handoff.reference} saved for a human agent.]")
    print(f"\nTo continue later: farezy chat --continue {agent.chat_id}")


def main() -> None:
    load_dotenv(find_dotenv(usecwd=True))
    parser = argparse.ArgumentParser(prog="farezy", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("setup", help="create the tables and load the sample data")
    p = commands.add_parser("chat", help="talk to the AI agent by typing")
    p.add_argument("--continue", dest="chat_id", help="the id of an earlier chat")
    p = commands.add_parser("serve", help="run the web chat, loading sample fares first if needed")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--web", help="folder with the built web page, to serve it as well")
    p = commands.add_parser("search", help="find the cheapest fares")
    p.add_argument("origin")
    p.add_argument("destination")
    p.add_argument("depart_date", help="YYYY-MM-DD")
    p.add_argument("--return", dest="return_date", help="YYYY-MM-DD")
    p.add_argument("--flex", dest="flex_days", type=int, default=0)
    p.add_argument("--max-stops", type=int)
    p.add_argument("--nearby", dest="include_nearby", action="store_true")
    p.add_argument("--passengers", type=int, default=1)
    p = commands.add_parser("dates", help="find the cheapest days in a month")
    p.add_argument("origin")
    p.add_argument("destination")
    p.add_argument("month", help="YYYY-MM")
    p.add_argument("--nights", dest="trip_nights", type=int)
    p = commands.add_parser("nearby", help="list nearby airports")
    p.add_argument("city")
    p = commands.add_parser("policy", help="answer a policy question")
    p.add_argument("question")
    commands.add_parser("log", help="write the test log as a CSV file, such as: farezy log > farezy-log.csv")
    args = vars(parser.parse_args())
    command = args.pop("command")

    try:
        with connect() as conn:
            if command == "setup":
                print(f"Loaded {seed(conn):,} sample fares")
            elif command == "serve":
                seed_if_needed(conn)
            elif command == "chat":
                chat(conn, args["chat_id"])
            elif command == "search":
                result = tools.search_fares(conn, FareSearch(**args))
                for option in result.options:
                    show(option)
                if not result.options:
                    print("No fares found. Closest dates:", ", ".join(map(str, result.closest_dates)) or "none")
                print("\n" + " ".join(filter(None, (result.coverage, result.notice))))
            elif command == "dates":
                result = tools.cheapest_dates(conn, CheapestDates(**args))
                for d in result.dates:
                    back = f" to {d.return_date}" if d.return_date else ""
                    print(f"{d.depart_date}{back}  {result.currency} {d.price_per_person:,.0f}")
                if not result.dates:
                    print("No fares found that month")
                elif result.typical_price:
                    print(f"Typical price: {result.typical_price}")
                print(" ".join(filter(None, (result.coverage, result.notice))))
            elif command == "nearby":
                for a in tools.nearby_airports(conn, args["city"]):
                    print(f"{a.iata}  {a.city}, {a.distance_km} km")
            elif command == "log":
                sys.stdout.buffer.write(testlog.to_csv(testlog.read(conn)).encode())
            elif command == "policy":
                result = tools.get_policy_answer(conn, args["question"])
                print("\n".join(a["answer"] for a in result.answers) or "No answer found")
        if command == "serve":
            import uvicorn  # only serve needs these

            from .server import create_app

            uvicorn.run(create_app(web=args["web"]), host=args["host"], port=args["port"])
    except tools.ToolError as error:
        hint = f". Did you mean {' or '.join(error.suggestions)}?" if error.suggestions else ""
        sys.exit(f"{error}{hint}")
    except (ChatError, ModelError) as error:
        sys.exit(str(error))
    except ValidationError as error:
        sys.exit("\n".join(e["msg"] for e in error.errors()))
