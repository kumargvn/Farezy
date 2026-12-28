// The conversation panel: talk or type to the agent, hear the answer and see the fares.

import { LANGUAGES, languageOf } from "./languages.js";
import { canListen, canRecord, findVoice, listen, play, recordInstead, records, speak, SpeechError, stopSpeaking, unlock } from "./speech.js";
import { el, money, showDate, showLength } from "./ui.js";

const WAKE_LIMIT = 120_000; // a free server that has been idle takes about a minute to start
const REPLY_LIMIT = 120_000;
const SPEECH_LIMIT = 45_000;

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

  async function speechService(path, body, type) {
    let response;
    try {
      response = await fetch(`${api}/api/${path}`, {
        method: "POST", headers: { "Content-Type": type }, body, signal: AbortSignal.timeout(SPEECH_LIMIT),
      });
    } catch {
      throw new ServerError("unavailable");
    }
    if (response.ok) return response;
    const { error } = await response.json().catch(() => ({}));
    throw new ServerError(error === "speech_limit" ? error : "speech");
  }

  return {
    /** Resolves when the server is running. After a failure, the next call tries again. */
    wake() {
      waking ??= knock().catch((error) => { waking = null; throw error; });
      return waking;
    },
    async send(text, spoken, lang) {
      await this.wake();
      let response;
      let body;
      try {
        response = await fetch(`${api}/api/chat`, {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ text, spoken, lang, chat_id: chatId }), signal: AbortSignal.timeout(REPLY_LIMIT),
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
    /** The words in a recording and their language. "auto" finds the language, and `current` is the one spoken so far. */
    async transcribe(recording, lang, current) {
      await this.wake();
      const query = new URLSearchParams(current ? { lang, current } : { lang });
      const response = await speechService(`listen?${query}`, recording, recording.type);
      return response.json();
    },
    /** The last answer as a sound file. */
    async readAloud(lang) {
      const response = await speechService("speak", JSON.stringify({ chat_id: chatId, lang }), "application/json");
      return response.arrayBuffer();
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
  let auto = canRecord; // whether each recording decides the language
  let known = false; // whether `lang` was spoken or picked, and is not just the browser's
  let state = "idle"; // idle, listening, thinking or speaking
  let talk = 0; // number of the spoken conversation in progress, or 0
  let talks = 0;
  let asking = false; // whether an answer is on its way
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
    if (who === "you") chooser.hidden = true;
    const bubble = el("p", { className: `bubble ${who}`, lang: languageOf(text, lang) }, text);
    log.append(bubble);
    log.scrollTop = log.scrollHeight;
    return bubble;
  }

  const recording = () => auto || records(lang);

  function showNote() {
    byId("chat-note").textContent = `${words().note} ${recording() ? words().records : words().listens}`;
  }

  /** Say that the voice will be recorded, before the microphone opens. Once for each language. */
  function warnOfRecording() {
    showNote();
    if (!recording() || log.querySelector(`.recording[lang="${lang}"]`)) return;
    add("notice", words().records).classList.add("recording");
  }

  function showFare(option, index) {
    const leg = (l, number = "") => el("div", { className: "fare-leg" },
      el("strong", {}, `${number}${l.departs.slice(11, 16)} ${l.origin_city} – ${l.arrives.slice(11, 16)} ${l.destination_city}`),
      el("span", {}, `${showDate(l.departs, undefined, lang)}, ${showLength(l.duration_minutes)}, ${l.stops ? words().stops(l.stops) : words().direct}`),
      el("span", {}, `${l.airline}. ${l.checked_bag_kg ? words().bag(l.checked_bag_kg) : l.checked_bags ? words().bags(l.checked_bags) : words().noBag}`));
    return el("article", { className: "fare" },
      el("div", {}, leg(option.outbound, `${index + 1}. `), option.inbound ? leg(option.inbound) : ""),
      el("div", { className: "fare-price" },
        el("b", { className: "price" }, money(option.total_price, option.currency)), el("span", {}, words().total),
        Number(option.saving) ? el("span", {}, words().saves(money(option.saving, option.currency))) : "",
        option.is_sample ? el("span", { className: "fare-test" }, words().test) : ""));
  }

  /** Send one message and show the answer. Returns the text to read out. */
  async function ask(text, spoken) {
    asking = true;
    show("thinking");
    const slow = setTimeout(() => { if (state === "thinking") status.textContent = words().waking; }, 5000);
    server.wake().then(() => {
      clearTimeout(slow);
      if (state === "thinking") status.textContent = words().thinking;
    }, () => {});
    try {
      const reply = await server.send(text, spoken, spoken ? lang : null);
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
      asking = false;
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
    if (!asking) show("idle", message);
  }

  /** Read text out, with the device's voice or else a sound file. Returns false if there is neither. */
  async function say(text, soundFile) {
    const mine = talk;
    show("speaking");
    const language = languageOf(text, lang);
    const voice = await findVoice(language);
    if (mine !== talk) return true;
    return voice === null ? play(soundFile()) : speak(text, language);
  }

  const greetingFile = async () => (await fetch(`greetings/${lang}.mp3`)).arrayBuffer(); // the same words as hello

  /** Listen, answer aloud and listen again, until the person stops or goes quiet. */
  async function converse(greeting) {
    const mine = talk = ++talks;
    warnOfRecording();
    if (greeting) await say(greeting, greetingFile);
    await quiet;
    while (mine === talk) {
      show("listening");
      let bubble;
      let heard;
      try {
        ear = listen(auto ? null : lang, (text) => {
          bubble ??= add("you", text);
          Object.assign(bubble, { textContent: text, lang: languageOf(text, lang) });
          log.scrollTop = log.scrollHeight;
        }, async (sound) => {
          show("thinking");
          const { text, lang: spoken } = await server.transcribe(sound, auto ? "auto" : lang, known ? lang : null);
          if (auto && spoken && mine === talk) { known = true; setLanguage(spoken); }
          return text;
        });
        heard = await ear.heard;
        ear = null;
      } catch (error) {
        ear = null;
        bubble?.remove();
        if (mine !== talk) return;
        const reason = error instanceof SpeechError || error instanceof ServerError ? error.message : "speech";
        if (["language", "network"].includes(reason) && recordInstead(lang)) {
          warnOfRecording();
          continue;
        }
        if (reason === "speech_limit" && auto && !records(lang)) { // the browser can still listen, in one language
          auto = false;
          setLanguage(lang);
          add("notice", words().autoOff);
          continue;
        }
        return endTalk(words()[reason]);
      }
      if (!heard || mine !== talk) bubble?.remove();
      if (mine !== talk) return;
      if (!heard) return endTalk(words().quiet);
      const answer = await ask(heard, true);
      if (mine !== talk) return show("idle");
      if (!answer) return endTalk();
      const spoken = await say(answer, () => server.readAloud(languageOf(answer, lang)));
      if (mine !== talk) return;
      if (!spoken) return endTalk(words()[(await findVoice(languageOf(answer, lang))) === null ? "noVoice" : "start"]);
    }
  }

  function setLanguage(next) {
    lang = next;
    picker.value = auto ? "auto" : next;
    panel.lang = next;
    const { type, send, close, hello } = words();
    input.placeholder = type;
    input.setAttribute("aria-label", type);
    byId("chat-send").textContent = send;
    byId("chat-close").setAttribute("aria-label", close);
    byId("chat-any").textContent = canRecord ? words().any : "";
    showNote();
    const greeting = log.querySelector(".bubble");
    if (greeting && log.children.length === 1) Object.assign(greeting, { textContent: hello, lang: next });
    show(state);
  }

  /** Keep to one language, or go back to finding it out. */
  function pick(choice) {
    auto = choice === "auto";
    known ||= !auto;
    setLanguage(auto ? lang : choice);
  }

  /** Start the conversation with a greeting. */
  function begin() {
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
      add("farezy", words().hello);
      chooser.hidden = false;
      if (auto) return begin();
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
    endTalk();
    input.value = "";
    add("you", text);
    await ask(text, false);
    show("idle");
  });
  if (canRecord) picker.append(el("option", { value: "auto" }, "Auto-detect"));
  picker.append(...Object.entries(LANGUAGES).map(([value, { name }]) => el("option", { value, lang: value }, name)));
  picker.addEventListener("change", () => {
    const talking = talk && state !== "thinking"; // after an answer, the conversation goes on in the new language
    if (talking) endTalk();
    pick(picker.value);
    if (talking) { unlock(); converse(chooser.hidden ? null : words().hello); }
  });
  byId("chat-choices").append(...Object.entries(LANGUAGES).map(([value, { name }]) =>
    el("button", { type: "button", lang: value, onclick() { endTalk(); pick(value); begin(); } }, name)));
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
  byId("chat-news").replaceChildren(el("strong", {}, "Try it now: "), "talk or type to Farezy in English, Hindi, Telugu, Tamil, Kannada, Malayalam or Marathi. It answers in the language you speak.");
}
