<picture>
  <source media="(prefers-color-scheme: dark)" srcset="brand/farezy-logo-tagline-dark.svg">
  <img src="brand/farezy-logo-tagline.svg" alt="Farezy. Low fares made easy. Just ask." width="420">
</picture>

Farezy is an AI travel agent for a tour operator that sells low-cost airline tickets. It finds cheap fares, explains the trade-offs, and sends a booking request to a human agent.

This repository holds the sample fare database, the tools that search it, an AI agent you can type to, and a web page with a fare search and a voice chat. **All fares, airlines and FAQ answers are made up.**

## Try it

You need Python 3.11 or later and Docker.

```sh
docker compose up -d
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -e . pytest
cp .env.example .env                                 # Windows: copy .env.example .env

farezy setup
farezy search Hyderabad Dubai 2027-03-12 --return 2027-03-19 --flex 3 --nearby
farezy dates Chennai Singapore 2027-04 --nights 5
farezy policy "Can I change my travel date?"
```

These commands need no AI key. If you set up Farezy before the chat was added, run `farezy setup` again.

Sample fares start on the day you run `farezy setup` and cover 330 days. Run it again to refresh them. Booking requests are kept.

## Chat with the agent

1. Create a key in [Google AI Studio](https://aistudio.google.com/apikey). A free key is enough for testing. Google may use free-tier chats to improve its products, so type made-up names and contacts, and turn on billing before real travelers use it.
2. Open `.env` and put the key after `GEMINI_API_KEY=`. Git ignores this file. Never put the key in any other file, a chat or a screenshot, because this repository is public.
3. Run `farezy chat`.

If the free limit is reached, the chat asks you to wait. Your conversation is kept.

To use another Gemini model, change `FAREZY_MODEL` in `.env`. To add another AI provider, add a class to `src/farezy/llm.py`.

From Python, `Agent(conn, load_model(), chat_id).reply(text)` answers one message. Chats are stored in the database, so any server can continue one.

## What the agent cannot do

These rules are checked in code, not only in the instructions to the AI:

- **Card numbers** are removed before a message reaches the AI or the database.
- **Amounts of 1,000 or more**, and smaller ones written after ₹, INR or Rs, must match a tool result or something the traveler wrote. Otherwise the reply is held back and rewritten. Airline names, times and amounts in words are not checked this way.
- **Booking requests** need an option found before the traveler's latest message, and a contact the traveler typed. Nothing is ever confirmed or ticketed.

Asking for a clear "yes" before sending a request, staying on topic and replying in the traveler's language depend on the AI following its instructions.

Chats hold names and contacts. They are deleted 30 days after the last message, the next time someone starts a chat. Booking requests are kept.

## Tests

`pytest` needs the database but no key. `pytest -m live -s` holds short conversations with the real AI in English, Hindi, Telugu and Arabic. It needs a key, and the free limit may stop some of them.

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
