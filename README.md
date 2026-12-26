<picture>
  <source media="(prefers-color-scheme: dark)" srcset="brand/farezy-logo-tagline-dark.svg">
  <img src="brand/farezy-logo-tagline.svg" alt="Farezy. Low fares made easy. Just ask." width="420">
</picture>

Farezy is a voice agent for a tour operator that sells low-cost airline tickets. It finds cheap fares, explains the trade-offs, and sends a booking request to a human agent.

This repository currently holds step 1: the sample fare database and the tools the agent will use. There is a demo web page, but no AI or voice yet. **All fares, airlines and FAQ answers are made up.**

## Try it

You need Python 3.11 or later and Docker.

```sh
docker compose up -d
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -e . pytest
export DATABASE_URL=postgresql://farezy:farezy@localhost:5432/farezy    # Windows PowerShell: $env:DATABASE_URL="..."

farezy setup
farezy search Hyderabad Dubai 2027-03-12 --return 2027-03-19 --flex 3 --nearby
farezy dates Chennai Singapore 2027-04 --nights 5
farezy policy "Can I change my travel date?"
pytest
```

Sample fares start on the day you run `farezy setup` and cover 330 days. Run it again to refresh them. Booking requests are kept.

## Demo page

`web/` is a page for trying the sample fares in a browser. It is plain files with no server: `web/build.py` writes the sample fares to one JSON file and `web/search.js` searches it. That file is a copy of the search in `tools.py`, and `tests/test_web.py` checks that both give the same answers, so change them together. The page cannot save booking requests.

```sh
python web/build.py dist
python -m http.server --directory dist
```

Netlify builds it from `netlify.toml`. Netlify does not run Python servers, so the agent will need another host, which this page can call. Fares cover 330 days from the last build.

## Tools

| Function in `farezy.tools` | What it does |
|---|---|
| `search_fares` | Cheapest 3 options, each a different airline or airport, with optional flexible dates and nearby airports, plus savings and trade-offs |
| `cheapest_dates` | Cheapest 5 days to leave in a month, one way or for a set number of nights |
| `nearby_airports` | Other airports in the same country within 300 km |
| `get_policy_answer` | Matching FAQ answers, or `found: false` so the agent does not guess |
| `create_booking_request` | Saves a request for a human. It never confirms or tickets anything |
| `handoff_to_human` | Puts the traveler in the queue for a human agent |

Card numbers are refused in every free-text field.

## Change the sample data

Edit these files in `src/farezy/data/`, then run `farezy setup`:

- `routes.csv`: one line per route, used in both directions
- `airlines.csv`: price level, stops, bags and change fees
- `airports.csv`: airports, with other names people use for the city
- `faq.csv`: policy questions and answers, in English

## Known limits

- A round trip is two one-way fares added together. Some airlines price return trips differently.
- Every passenger is charged the adult fare. A human agent confirms child and infant fares.
- FAQ search matches English words, so the agent must translate a question before calling it.
