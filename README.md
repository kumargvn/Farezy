<picture>
  <source media="(prefers-color-scheme: dark)" srcset="brand/farezy-logo-tagline-dark.svg">
  <img src="brand/farezy-logo-tagline.svg" alt="Farezy. Low fares made easy. Just ask." width="420">
</picture>

Farezy is an AI travel agent for a tour operator that sells low-cost airline tickets. It finds cheap fares, explains the trade-offs, and sends a booking request to a human agent.

This repository holds the sample fare database, the tools that search it, an AI agent you can type to, and a web page with a fare search and a voice chat. **The sample fares, airlines and FAQ answers are made up.** It can also search [Duffel](https://duffel.com) in test mode, where airlines are real but prices are not.

## Try it

You need Python 3.11 or later and Docker.

```sh
docker compose up -d
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -e . pytest httpx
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

The free tier allows 15 model calls a minute, and one message usually takes 1 to 3. If the limit is reached, the chat asks you to wait. Your conversation is kept.

To use another Gemini model, change `FAREZY_MODEL` in `.env`. To add another AI provider, add a class to `src/farezy/llm.py`.

### Talk to it in the browser

```sh
python web/build.py dist --api .
farezy serve --web dist
```

Open http://localhost:8000 in Chrome, Edge or Safari and choose **Talk to Farezy**. Speak English, Hindi, Telugu, Tamil, Kannada, Malayalam or Marathi. Farezy works out which one it is, answers aloud in it, shows the fares and listens again until you stop. You can also type.

**Finding the language** needs a recording, because browsers can only listen for one language that they are told. The page records until you pause, and Google turns the recording into text and names the language. The page says so first, because Google may keep recordings on the free tier. Farezy does not store them. You can switch language in the middle of a chat. When only a few words are said, such as "yes, send it", the language of the chat so far decides.

You can also pick a language in the list at the top. The page then uses the browser's own listening if it has it, which is free and has no daily limit here. It does the same if Google's limit is reached.

For reading aloud, the page uses the browser's own voices first. The browser may send your voice to its maker's speech service. This is what browsers offer, from their published lists and not from tests on each device:

| | Listens | Speaks |
|---|---|---|
| Chrome on Android | All seven | All but Marathi and Malayalam are in the lists. Those two depend on the phone |
| Edge on a computer | If its speech service is reachable | All but Malayalam are in the lists |
| Chrome on Windows | All seven | English and Hindi, and Tamil if Windows has its voice |
| Safari on iPhone and Mac | English and Hindi | All but Malayalam are in the lists |
| Firefox | No | If the device has a voice |

**The chat server fills the gaps** with online speech services:

- Google listens, on the same key as the chat. It allows 30 recordings a minute, and its documentation lists 300 a day.
- To speak, the page plays a sound file of the answer. The greetings are files in `web/greetings`, so they use none of the allowance.
- Azure reads the answers if `AZURE_SPEECH_KEY` and `AZURE_SPEECH_REGION` are set. Its Free F0 tier allows 500,000 characters a month, roughly 2,000 answers. Answers go to Microsoft, including any name and contact that they repeat. The S0 tier costs money.
- Google reads them if Azure is not set up or cannot answer. It allows 3 answers a minute for each model, and others report 10 a day. Farezy uses four models in turn, so expect about 40 a day for everyone together.
- After that, Farezy answers in writing. Devices with their own voice are not affected.

`web/speech.js` decides which one is used, and `src/farezy/speech.py` is the only file that knows these services. To add a language, see the top of `web/languages.js`.

From Python, `Agent(conn, load_model(), chat_id).reply(text)` answers one message. Chats are stored in the database, so any server can continue one.

## What the agent cannot do

These rules are checked in code, not only in the instructions to the AI:

- **Card numbers** are removed before a message reaches the AI or the database.
- **Amounts of 1,000 or more**, and smaller ones written after ₹, INR or Rs, must match a tool result or something the traveler wrote. Otherwise the reply is held back and rewritten. Rupee amounts written in words in any of the page's languages are held back too. Airline names, times and amounts in words in other languages are not checked this way.
- **Booking requests** need an option and a typed contact from before the traveler's latest message, so the agent has to ask before it sends one. If the traveler asked for the cheapest and the request is for a dearer option, the agent has to ask once more. Nothing is ever confirmed or ticketed.

Asking for missing dates instead of guessing, reading the details back, staying on topic and replying in the traveler's language depend on the AI following its instructions.

**Saved names and contacts** are not sent to the AI, because Google may keep chats on the free tier. The AI writes `SAVED_NAME` and `SAVED_CONTACT`, and the server puts in the real ones. A request with a saved contact is refused unless the reply that the traveler is answering showed that contact.

**Message limits** apply to the web chat: 8 a minute and 150 a day for each network address, and 500 a day for everyone together. Speech through the server has its own limits: for each address 8 recordings a minute and 80 a day, and 8 spoken answers a minute and 60 a day. For everyone together it is 20 and 250 recordings, and 15 and 200 answers. All are set in `src/farezy/server.py`. Addresses are deleted about a day later, when the next message arrives.

Chats hold names and contacts. They are deleted 30 days after the last message, the next time someone starts a chat. Booking requests are kept.

## Signing in

Travelers can sign in with Google so that Farezy remembers their name, email or phone, home airport and chat language. It is optional. The button shows when the page is built with a chat server and there is a Google client ID.

To get one, create a **Web application** client in [Google Cloud](https://console.cloud.google.com/auth/clients). Under **Authorized JavaScript origins** add the page's addresses, plus `http://localhost` and `http://localhost:8000` for testing. Put the ID in `GOOGLE_CLIENT_ID` in `src/farezy/accounts.py`, or set the environment variable of the same name for both the page build and the server. The ID is public, and the client secret is not used.

- The server checks Google's signed token, then gives the page its own session token, which lasts 90 days. The page keeps it in the browser's local storage, because the page and the server have different addresses and some browsers block cookies between them. The database holds only a hash of it.
- **Delete my profile** removes the profile and ends its sessions on every device. Booking requests stay with the human agents.
- `src/farezy/accounts.py` holds all of this, and `web/account.js` is its page.

## Tests

`pytest` needs the database but no key. `pytest -m live -s` holds short conversations with the real AI in English, Hindi, Telugu and Arabic. It needs a key, and the free limit may stop some of them.

## Search Duffel instead of the sample fares

1. In Duffel, keep **Test mode** on and create a token under **Developers**, then **Access tokens**. It starts with `duffel_test_`.
2. Put it after `DUFFEL_TOKEN=` in `.env`, or in the settings of the server that runs the chat. Never put it in this repository.

`farezy search`, `farezy dates` and the chat then use Duffel. Without the token they use the sample fares. The demo page always uses the sample fares.

- **Prices are not real** in test mode, although the airline names are. Every option is marked, on the page and in the tool results. Live tokens are refused, because live fares need more work first.
- **Each question runs at most 8 searches**, since Duffel allows 30 a minute in test mode and [charges for searches beyond 1,500 per booking](https://duffel.com/pricing) in live mode. The exact request comes first, then nearby airports, then the closest dates. For a month, 8 days are checked, spread evenly. `coverage` says what was searched.
- **Prices are converted to rupees** at the daily reference rate from [Frankfurter](https://frankfurter.dev), which is free and needs no key. They are approximate, and the supplier's price is kept in `converted_from`. If the rate cannot be loaded, prices stay in Duffel's currency.
- **Before a booking request is saved**, the offer is checked again. If the price went up, the traveler has to agree again. Offers expire after about 30 minutes.
- **Fares are not saved for later searches.** Duffel's [agreement](https://duffel.com/services-agreement) does not clearly allow it, so ask Duffel first. Chats and booking requests do keep the options a traveler was shown.
- Only the airports in `airports.csv` can be searched.

`DUFFEL_TOKEN=... pytest -m live tests/test_duffel.py` checks the connection.

## Demo page

`web/` is a page for trying the sample fares in a browser. It is plain files with no server: `web/build.py` writes the sample fares to one JSON file and `web/search.js` searches it. That file is a copy of the search in `tools.py`, and `tests/test_web.py` checks that both give the same answers, so change them together. The page cannot save booking requests.

```sh
python web/build.py dist
python -m http.server --directory dist
```

Netlify builds it from `netlify.toml`. Netlify does not run Python servers, so the chat runs on another host, described below. The page shows the chat only when it is built with `--api` and that server's address. If the address changes, update it in both places in `netlify.toml`. Fares cover 330 days from the last build.

## Put the chat online for free

`render.yaml` describes the server for [Render](https://render.com/docs/free), and [Neon](https://neon.com/pricing) can hold the database. Both have free plans.

1. In Neon, create a project and copy its connection string with **connection pooling off**.
2. Open [Render's deploy page for this repository](https://render.com/deploy?repo=https://github.com/kumargvn/farezy/tree/main), and paste the connection string as `DATABASE_URL` and your Gemini key as `GEMINI_API_KEY`.

To add the Azure voices, enter `AZURE_SPEECH_KEY` and `AZURE_SPEECH_REGION` under **Environment** in Render. If the service was created from the repository's public address, Render does not notice new commits, so choose **Manual Deploy**, then **Deploy latest commit** after each merge.

The first start loads the sample fares, and they are refreshed when they are over a month old. Render's free servers sleep after 15 minutes without visitors, and the next visitor waits about a minute.

`FAREZY_IP_HEADER` names the header with the visitor's address. On another host, set it only if that host always overwrites the header, or visitors can fake it to avoid the limit.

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

- A sample round trip is two one-way fares added together. Some airlines price return trips differently.
- Every passenger is charged the adult fare. A human agent confirms child and infant fares.
- FAQ search matches English words, so the agent must translate a question before calling it.
