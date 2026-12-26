// The conversation panel: talk or type to the agent, hear the answer and see the fares.

import { canListen, findVoice, listen, speak, SpeechError, stopSpeaking, unlock } from "./speech.js";
import { el, money, showDate, showLength } from "./ui.js";

const WAKE_LIMIT = 120_000; // a free server that has been idle takes about a minute to start
const REPLY_LIMIT = 120_000;

const LANGUAGES = {
  "en-IN": {
    name: "English",
    hello: "Hello, I'm Farezy. Where would you like to fly, and when?",
    start: "Tap to talk", listening: "Listening. Tap to stop.", thinking: "Finding an answer", speaking: "Tap to interrupt",
    waking: "Starting up. This can take a minute.", type: "Or type here", send: "Send", close: "Close", end: "End conversation",
    direct: "Direct", stops: (n) => `${n} stop${n === 1 ? "" : "s"}`, total: "total", saves: (m) => `Saves ${m}`, bag: (kg) => `${kg} kg bag included`, noBag: "No checked bag", bags: (n) => `${n} checked bag${n === 1 ? "" : "s"} included`, test: "Test price, not real",
    request: (r) => `Request ${r} sent to a travel agent. This is not a confirmed booking.`, handoff: (r) => `Passed to a travel agent. Your reference is ${r}.`,
    quiet: "I didn't hear anything. Tap to try again.",
    noListen: "This browser can't listen. Type below, or open this page in Chrome, Edge or Safari.",
    noVoice: "This device has no English voice, so I answer in writing.",
    microphone: "I can't use the microphone. Allow it in your browser's settings for this page, or type instead.",
    network: "The browser's speech service can't be reached. Please type instead.",
    language: "This browser can't listen in English. Please type instead.",
    speech: "Listening didn't work. Tap to try again, or type instead.",
    too_many_messages: "That is a lot of messages. Please wait a while and try again.",
    ai_limit: "Farezy has reached its free limit. Please wait a minute and try again. If that doesn't help, come back tomorrow.",
    chat_not_found: "That conversation has expired. Please send your message again to start a new one.",
    bad_message: "I couldn't read that message. Please try a shorter one.",
    unavailable: "Farezy can't answer right now. Please try again in a moment.",
    note: "Test version. Prices are not real, even with real airline names. Use a made-up name and contact, and never give card details. Your browser's speech service turns your voice into text, and Google's AI may keep chats to improve its products.",
  },
  "hi-IN": {
    name: "हिन्दी",
    hello: "नमस्ते, मैं फ़ेयरज़ी हूँ। आप कहाँ और कब जाना चाहते हैं?",
    start: "बोलने के लिए दबाएँ", listening: "सुन रहा हूँ। रोकने के लिए दबाएँ।", thinking: "जवाब ढूँढ रहा हूँ", speaking: "बीच में बोलने के लिए दबाएँ",
    waking: "शुरू हो रहा है। इसमें एक मिनट लग सकता है।", type: "या यहाँ लिखें", send: "भेजें", close: "बंद करें", end: "बातचीत खत्म करें",
    direct: "सीधी उड़ान", stops: (n) => `${n} स्टॉप`, total: "कुल", saves: (m) => `${m} की बचत`, bag: (kg) => `${kg} किलो बैग शामिल`, noBag: "चेक-इन बैग शामिल नहीं", bags: (n) => `${n} चेक-इन बैग शामिल`, test: "टेस्ट कीमत, असली नहीं",
    request: (r) => `अनुरोध ${r} ट्रैवल एजेंट को भेज दिया गया है। यह पक्की बुकिंग नहीं है।`, handoff: (r) => `आपकी बात ट्रैवल एजेंट तक पहुँचा दी गई है। आपका संदर्भ नंबर ${r} है।`,
    quiet: "कुछ सुनाई नहीं दिया। फिर से बोलने के लिए दबाएँ।",
    noListen: "यह ब्राउज़र सुन नहीं सकता। नीचे लिखें, या यह पेज Chrome, Edge या Safari में खोलें।",
    noVoice: "इस डिवाइस में हिन्दी आवाज़ नहीं है, इसलिए मैं लिखकर जवाब दूँगा।",
    microphone: "माइक्रोफ़ोन नहीं चल रहा। ब्राउज़र की सेटिंग में इस पेज को अनुमति दें, या लिखें।",
    network: "ब्राउज़र की आवाज़ सेवा से संपर्क नहीं हो पाया। कृपया लिखें।",
    language: "यह ब्राउज़र हिन्दी नहीं सुन सकता। कृपया लिखें।",
    speech: "सुनने में दिक्कत हुई। फिर से दबाएँ, या लिखें।",
    too_many_messages: "बहुत सारे संदेश हो गए। कृपया थोड़ी देर बाद कोशिश करें।",
    ai_limit: "फ़ेयरज़ी की मुफ़्त सीमा पूरी हो गई है। एक मिनट रुककर फिर कोशिश करें। फिर भी न चले, तो कल आएँ।",
    chat_not_found: "यह बातचीत पुरानी हो गई है। नई शुरू करने के लिए संदेश फिर से भेजें।",
    bad_message: "यह संदेश समझ नहीं आया। कृपया छोटा संदेश भेजें।",
    unavailable: "फ़ेयरज़ी अभी जवाब नहीं दे सकता। कृपया थोड़ी देर में कोशिश करें।",
    note: "यह टेस्ट है। एयरलाइन का नाम असली हो, तब भी किराए असली नहीं हैं। बनावटी नाम और संपर्क दें, और कार्ड की जानकारी कभी न दें। आपके ब्राउज़र की सेवा आवाज़ को लिखाई में बदलती है, और Google का AI अपने उत्पाद सुधारने के लिए बातचीत रख सकता है।",
  },
  "te-IN": {
    name: "తెలుగు",
    hello: "నమస్కారం, నేను ఫేర్‌జీ. మీరు ఎక్కడికి, ఎప్పుడు వెళ్లాలనుకుంటున్నారు?",
    start: "మాట్లాడటానికి నొక్కండి", listening: "వింటున్నాను. ఆపడానికి నొక్కండి.", thinking: "సమాధానం వెతుకుతున్నాను", speaking: "మధ్యలో మాట్లాడటానికి నొక్కండి",
    waking: "ప్రారంభమవుతోంది. ఒక నిమిషం పట్టవచ్చు.", type: "లేదా ఇక్కడ టైప్ చేయండి", send: "పంపండి", close: "మూసివేయండి", end: "సంభాషణ ముగించండి",
    direct: "నేరుగా", stops: (n) => `${n} స్టాప్`, total: "మొత్తం", saves: (m) => `${m} ఆదా`, bag: (kg) => `${kg} కిలోల బ్యాగ్ ఉంది`, noBag: "చెక్-ఇన్ బ్యాగ్ లేదు", bags: (n) => `చెక్-ఇన్ బ్యాగ్‌లు: ${n}`, test: "పరీక్ష ధర, నిజమైనది కాదు",
    request: (r) => `అభ్యర్థన ${r} ట్రావెల్ ఏజెంట్‌కు పంపబడింది. ఇది ఖరారైన బుకింగ్ కాదు.`, handoff: (r) => `మీ విషయం ట్రావెల్ ఏజెంట్‌కు చేరింది. మీ రిఫరెన్స్ ${r}.`,
    quiet: "ఏమీ వినిపించలేదు. మళ్లీ ప్రయత్నించడానికి నొక్కండి.",
    noListen: "ఈ బ్రౌజర్ వినలేదు. కింద టైప్ చేయండి, లేదా ఈ పేజీని Chrome, Edge లేదా Safari లో తెరవండి.",
    noVoice: "ఈ పరికరంలో తెలుగు వాయిస్ లేదు, కాబట్టి రాసి సమాధానం ఇస్తాను. కంప్యూటర్‌లో Edge లో తెలుగు వాయిస్ ఉంటుంది.",
    microphone: "మైక్రోఫోన్ పనిచేయడం లేదు. బ్రౌజర్ సెట్టింగ్‌లలో ఈ పేజీకి అనుమతి ఇవ్వండి, లేదా టైప్ చేయండి.",
    network: "బ్రౌజర్ వాయిస్ సేవ అందుబాటులో లేదు. దయచేసి టైప్ చేయండి.",
    language: "ఈ బ్రౌజర్ తెలుగు వినలేదు. దయచేసి టైప్ చేయండి.",
    speech: "వినడంలో సమస్య వచ్చింది. మళ్లీ నొక్కండి, లేదా టైప్ చేయండి.",
    too_many_messages: "చాలా సందేశాలు వచ్చాయి. కాసేపు ఆగి మళ్లీ ప్రయత్నించండి.",
    ai_limit: "ఫేర్‌జీ ఉచిత పరిమితి పూర్తయింది. ఒక నిమిషం ఆగి మళ్లీ ప్రయత్నించండి. అప్పటికీ పనిచేయకపోతే, రేపు రండి.",
    chat_not_found: "ఆ సంభాషణ గడువు ముగిసింది. కొత్తది ప్రారంభించడానికి సందేశాన్ని మళ్లీ పంపండి.",
    bad_message: "ఆ సందేశం అర్థం కాలేదు. దయచేసి చిన్న సందేశం పంపండి.",
    unavailable: "ఫేర్‌జీ ఇప్పుడు సమాధానం ఇవ్వలేదు. కాసేపటి తర్వాత ప్రయత్నించండి.",
    note: "ఇది పరీక్ష వెర్షన్. ఎయిర్‌లైన్ పేరు నిజమైనదైనా, ధరలు నిజమైనవి కావు. కల్పిత పేరు, కాంటాక్ట్ ఇవ్వండి. కార్డ్ వివరాలు ఎప్పుడూ ఇవ్వకండి. మీ బ్రౌజర్ సేవ మీ మాటలను అక్షరాలుగా మారుస్తుంది, Google AI తన ఉత్పత్తులను మెరుగుపరచడానికి చాట్‌లను ఉంచుకోవచ్చు.",
  },
};

/** The language a reply is written in, which may differ from the one picked. */
const languageOf = (text) => (/[\u0C00-\u0C7F]/.test(text) ? "te-IN" : /[\u0900-\u097F]/.test(text) ? "hi-IN" : "en-IN");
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

  let lang = Object.keys(LANGUAGES).find((l) => navigator.language.startsWith(l.slice(0, 2))) ?? "en-IN";
  let state = "idle"; // idle, listening, thinking or speaking
  let talk = 0; // number of the spoken conversation in progress, or 0
  let talks = 0;
  let ear = null;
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
    const bubble = el("p", { className: `bubble ${who}`, lang: languageOf(text) }, text);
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
    ear?.stop();
    ear = null;
    stopSpeaking();
    if (state !== "thinking") show("idle", message);
  }

  /** Read text out. Returns false if this device has no voice for it. */
  async function say(text) {
    show("speaking");
    return speak(text, languageOf(text));
  }

  /** Listen, answer aloud and listen again, until the person stops or goes quiet. */
  async function converse(greeting) {
    const mine = talk = ++talks;
    if (greeting) await say(greeting);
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
      } catch (error) {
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
      if (!spoken) return endTalk(words()[(await findVoice(languageOf(answer))) === null ? "noVoice" : "start"]);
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

  function open() {
    if (panel.open) return;
    panel.showModal();
    server.wake().catch(() => {}); // start the server while the person is still thinking
    if (!log.children.length) add("farezy", words().hello);
    show(state);
    (canListen ? mic : input).focus();
  }

  mic.hidden = !canListen;
  mic.addEventListener("click", () => {
    if (state === "listening" || state === "thinking") return endTalk();
    if (state === "speaking" && talk) return stopSpeaking(); // the conversation goes on by listening
    unlock();
    converse(log.children.length === 1 ? words().hello : null);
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
  picker.append(...Object.entries(LANGUAGES).map(([value, { name }]) => el("option", { value, lang: value }, name)));
  picker.addEventListener("change", () => { endTalk(); setLanguage(picker.value); });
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
  byId("chat-news").replaceChildren(el("strong", {}, "Try it now: "), "talk or type to Farezy in English, Hindi or Telugu.");
}
