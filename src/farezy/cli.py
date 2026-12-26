"""Try the tools from a terminal. Run `farezy --help`."""

import argparse
import sys

from pydantic import ValidationError

from . import tools
from .db import connect
from .models import CheapestDates, FareSearch, Option
from .seed import seed


def show(option: Option) -> None:
    print(f"\n{option.currency} {option.total_price:,.0f} total"
          + (f"  (saves {option.saving:,.0f})" if option.saving else ""))
    for leg in filter(None, (option.outbound, option.inbound)):
        print(f"  {leg.origin} {leg.departs:%a %d %b %Y %H:%M} to {leg.destination} {leg.arrives:%a %d %b %H:%M}, "
              f"{leg.duration_minutes // 60}h{leg.duration_minutes % 60:02}, {leg.airline}")
    for note in option.trade_offs:
        print(f"  - {note}")
    print(f"  id: {option.itinerary_id}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="farezy", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("setup", help="create the tables and load the sample data")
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
    args = vars(parser.parse_args())
    command = args.pop("command")

    try:
        with connect() as conn:
            if command == "setup":
                print(f"Loaded {seed(conn):,} sample fares")
            elif command == "search":
                result = tools.search_fares(conn, FareSearch(**args))
                for option in result.options:
                    show(option)
                if not result.options:
                    print("No fares found. Closest dates:", ", ".join(map(str, result.closest_dates)) or "none")
                print(f"\n{result.notice}")
            elif command == "dates":
                result = tools.cheapest_dates(conn, CheapestDates(**args))
                for d in result.dates:
                    back = f" to {d.return_date}" if d.return_date else ""
                    print(f"{d.depart_date}{back}  {result.currency} {d.price_per_person:,.0f}")
                print(f"Typical price: {result.typical_price}" if result.dates else "No fares that month")
            elif command == "nearby":
                for a in tools.nearby_airports(conn, args["city"]):
                    print(f"{a.iata}  {a.city}, {a.distance_km} km")
            elif command == "policy":
                result = tools.get_policy_answer(conn, args["question"])
                print("\n".join(a["answer"] for a in result.answers) or "No answer found")
    except tools.ToolError as error:
        hint = f". Did you mean {' or '.join(error.suggestions)}?" if error.suggestions else ""
        sys.exit(f"{error}{hint}")
    except ValidationError as error:
        sys.exit("\n".join(e["msg"] for e in error.errors()))
