// The conversation panel: talk or type to the agent, hear the answer and see the fares.

import { LANGUAGES, languageOf } from "./languages.js";
import { canListen, findVoice, listen, speak, SpeechError, stopSpeaking, unlock } from "./speech.js";
import { el, money, showDate, showLength } from "./ui.js";

const WAKE_LIMIT = 120_000; // a free server that has been idle takes about a minute to start
const REPLY_LIMIT = 120_000;

const pause = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });

class ServerError extends Error {}

/** The agent's server. Throws a ServerError named after one of the messages above. */
function connect(api) {
  let chatId = null;
  let waking = null;

  async function knock() {
    const giveUp = Date.now() + WAKE_LIMIT;
    while (Date.now() < giveUp) {
      try {
        const response = await fetch(`${api}/api/health`, { signal: AbortSignal.timeout(giveUp - Date.now()) });
        if (response.ok) return;
      } catch { /* still starting, or offline */ }
      await pause(3000);
    }
    throw new ServerError("unavailable");
  }

  return {
    /** Resolves when the server is running. After a failure, the next call tries again. */
    wake() {
      waking ??= knock().catch((error) => { waking = null; throw error; });
      return waking;
    },
    async send(text, spoken) {
      await this.wake();
      let response;
      let body;
      try {
        response = await fetch(`${api}/api/chat`, {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ text, spoken, chat_id: chatId }), signal: AbortSignal.timeout(REPLY_LIMIT),
        });
        body = await response.json();
      } catch {
        waking = null; // it may have gone to sleep
        throw new ServerError("unavailable");
      }
      if (body.error === "chat_not_found") chatId = null;
      if (!response.ok) throw new ServerError(body.error in LANGUAGES["en-IN"] ? body.error : "unavailable");
      chatId = body.chat_id;
      return body;
    },
  };
}

/** Connect the panel to the agent at this address. An empty address means the page's own server. */
export function startChat(api) {
  const server = connect(api);
  const byId = (id) => document.getElementById(id);
  const panel = byId("chat");
  const log = byId("chat-log");
  const mic = byId("chat-mic");
  const status = byId("chat-status");
  const input = byId("chat-text");
  const picker = byId("chat-language");
  const chooser = byId("chat-choose");

  let lang = Object.keys(LANGUAGES).find((l) => navigator.language.startsWith(l.slice(0, 2))) ?? "en-IN";
  let state = "idle"; // idle, listening, thinking or speaking
  let talk = 0; // number of the spoken conversation in progress, or 0
  let talks = 0;
  let ear = null;
  let quiet = null; // settles when the last recognition has let go of the microphone
  const words = () => LANGUAGES[lang];

  function show(next, message) {
    state = next;
    panel.dataset.state = next;
    const label = words()[{ idle: "start" }[next] ?? next];
    status.textContent = message ?? (next === "idle" && !canListen ? words().noListen : label);
    mic.setAttribute("aria-label", next === "thinking" ? words().end : label);
    byId("chat-send").disabled = next === "thinking";
  }

  function add(who, text) {
    const bubble = el("p", { className: `bubble ${who}`, lang: languageOf(text, lang) }, text);
    log.append(bubble);
    log.scrollTop = log.scrollHeight;
    return bubble;
  }

  function showFare(option) {
    const leg = (l) => el("div", { className: "fare-leg" },
      el("strong", {}, `${l.departs.slice(11, 16)} ${l.origin_city} – ${l.arrives.slice(11, 16)} ${l.destination_city}`),
      el("span", {}, `${showDate(l.departs, undefined, lang)}, ${showLength(l.duration_minutes)}, ${l.stops ? words().stops(l.stops) : words().direct}`),
      el("span", {}, `${l.airline}. ${l.checked_bag_kg ? words().bag(l.checked_bag_kg) : l.checked_bags ? words().bags(l.checked_bags) : words().noBag}`));
    return el("article", { className: "fare" },
      el("div", {}, leg(option.outbound), option.inbound ? leg(option.inbound) : ""),
      el("div", { className: "fare-price" },
        el("b", { className: "price" }, money(option.total_price, option.currency)), el("span", {}, words().total),
        Number(option.saving) ? el("span", {}, words().saves(money(option.saving, option.currency))) : "",
        option.is_sample ? el("span", { className: "fare-test" }, words().test) : ""));
  }

  /** Send one message and show the answer. Returns the text to read out. */
  async function ask(text, spoken) {
    show("thinking");
    const slow = setTimeout(() => { if (state === "thinking") status.textContent = words().waking; }, 5000);
    server.wake().then(() => {
      clearTimeout(slow);
      if (state === "thinking") status.textContent = words().thinking;
    }, () => {});
    try {
      const reply = await server.send(text, spoken);
      const answer = reply.text.replace(/\*\*/g, "");
      const bubble = add("farezy", answer);
      if (reply.options.length) log.append(el("div", { className: "fares-found" }, ...reply.options.map(showFare)));
      if (reply.booking) add("notice", words().request(reply.booking.reference));
      if (reply.handoff) add("notice", words().handoff(reply.handoff.reference));
      bubble.scrollIntoView({ block: "start" });
      return answer;
    } catch (error) {
      if (!(error instanceof ServerError)) console.error(error);
      add("notice", words()[error instanceof ServerError ? error.message : "unavailable"]);
      return null;
    } finally {
      clearTimeout(slow);
    }
  }

  function endTalk(message) {
    talk = 0;
    if (ear) {
      ear.stop();
      quiet = Promise.race([ear.heard.catch(() => {}), pause(1000)]);
      ear = null;
    }
    stopSpeaking();
    if (state !== "thinking") show("idle", message);
  }

  /** Read text out. Returns false if this device has no voice for it. */
  async function say(text) {
    show("speaking");
    return speak(text, languageOf(text, lang));
  }

  /** Listen, answer aloud and listen again, until the person stops or goes quiet. */
  async function converse(greeting) {
    const mine = talk = ++talks;
    if (greeting) await say(greeting);
    await quiet;
    while (mine === talk) {
      show("listening");
      let bubble;
      let heard;
      try {
        ear = listen(lang, (text) => {
          bubble ??= add("you", text);
          bubble.textContent = text;
          log.scrollTop = log.scrollHeight;
        });
        heard = await ear.heard;
        ear = null;
      } catch (error) {
        ear = null;
        if (mine !== talk) return;
        return endTalk(words()[error instanceof SpeechError ? error.message : "speech"]);
      }
      if (mine !== talk) { bubble?.remove(); return; }
      if (!heard) return endTalk(words().quiet);
      const answer = await ask(heard, true);
      if (mine !== talk) return show("idle");
      if (!answer) return endTalk();
      const spoken = await say(answer);
      if (mine !== talk) return;
      if (!spoken) return endTalk(words()[(await findVoice(languageOf(answer, lang))) === null ? "noVoice" : "start"]);
    }
  }

  function setLanguage(next) {
    lang = next;
    picker.value = next;
    panel.lang = next;
    const { type, send, close, note, hello } = words();
    input.placeholder = type;
    input.setAttribute("aria-label", type);
    byId("chat-send").textContent = send;
    byId("chat-close").setAttribute("aria-label", close);
    byId("chat-note").textContent = note;
    const greeting = log.querySelector(".bubble");
    if (greeting && log.children.length === 1) Object.assign(greeting, { textContent: hello, lang: next });
    show(state);
  }

  /** Show the languages instead of the conversation, or the other way round. */
  function choosing(on) {
    chooser.hidden = !on;
    log.hidden = picker.hidden = byId("chat-voice").hidden = on;
    if (!on && !log.children.length) add("farezy", words().hello);
  }

  /** One tap on a language starts the conversation in it. */
  function begin(next) {
    setLanguage(next);
    choosing(false);
    if (!canListen) return input.focus();
    mic.focus();
    unlock();
    converse(words().hello);
  }

  function open() {
    if (panel.open) return;
    panel.showModal();
    server.wake().catch(() => {}); // start the server while the person is still thinking
    if (log.children.length <= 1) { // nothing has been said yet
      log.replaceChildren();
      choosing(true);
      chooser.querySelector("button").focus();
    }
    show(state);
  }

  mic.hidden = !canListen;
  mic.addEventListener("click", () => {
    if (state === "listening" || state === "thinking") return endTalk();
    if (state === "speaking" && talk) return stopSpeaking(); // the conversation goes on by listening
    unlock();
    converse();
  });
  byId("chat-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const text = input.value.trim();
    if (!text || state === "thinking") return;
    choosing(false);
    endTalk();
    input.value = "";
    add("you", text);
    await ask(text, false);
    show("idle");
  });
  picker.append(...Object.entries(LANGUAGES).map(([value, { name }]) => el("option", { value, lang: value }, name)));
  picker.addEventListener("change", () => {
    const talking = talk && state !== "thinking"; // after an answer, the conversation goes on in the new language
    if (talking) endTalk();
    setLanguage(picker.value);
    if (talking) { unlock(); converse(log.children.length === 1 ? words().hello : null); }
  });
  byId("chat-choices").append(...Object.entries(LANGUAGES).map(([value, { name, english }]) =>
    el("button", { type: "button", onclick: () => begin(value) },
      el("strong", { lang: value }, name), name === english ? "" : el("span", {}, english))));
  byId("chat-hint").textContent = canListen ? "Tap one and start talking." : "Tap one, then type your question.";
  byId("chat-close").addEventListener("click", () => panel.close());
  panel.addEventListener("close", () => endTalk());
  document.addEventListener("visibilitychange", () => { if (document.hidden && talk) endTalk(); });

  setLanguage(lang);
  for (const button of document.querySelectorAll(".talk")) {
    button.hidden = false;
    button.addEventListener("click", open);
  }
  // The floating button is for when the first one is out of sight.
  const [first, floating] = document.querySelectorAll(".talk");
  new IntersectionObserver(([entry]) => { floating.hidden = entry.isIntersecting; }).observe(first);
  byId("chat-news").replaceChildren(el("strong", {}, "Try it now: "), "talk or type to Farezy in English, Hindi, Telugu, Tamil, Kannada, Malayalam or Marathi.");
}
