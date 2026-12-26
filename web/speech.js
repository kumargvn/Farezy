// Listening and speaking. Only this file knows which speech service is in use.
//
// It uses the browser's own speech features, which are free and need no key. To use another service, keep
// these exports: canListen, listen, unlock, findVoice, speak and stopSpeaking.

const Recognition = window.SpeechRecognition ?? window.webkitSpeechRecognition;
const synth = window.speechSynthesis;
const LONGEST = 140; // characters. Chrome cuts off its online voices after about 14 seconds.

export const canListen = Boolean(Recognition);

/** Why listening failed: "microphone", "network", "language" or "speech". */
export class SpeechError extends Error {}
const REASONS = {
  "not-allowed": "microphone", "service-not-allowed": "microphone", "audio-capture": "microphone",
  network: "network", "language-not-supported": "language",
};

/**
 * Listen until the person pauses. `heard` resolves to what they said, or "" if they said nothing.
 * onWords gets the words so far. stop() ends early and drops them.
 */
export function listen(lang, onWords) {
  const recognition = new Recognition();
  Object.assign(recognition, { lang, interimResults: true, continuous: false });
  let words = "";
  let stopped = false;
  const heard = new Promise((resolve, reject) => {
    recognition.onresult = (event) => {
      words = [...event.results].map((r) => r[0].transcript).join(" ").replace(/\s+/g, " ").trim();
      if (!stopped) onWords(words);
    };
    recognition.onerror = ({ error }) => {
      if (stopped || error === "no-speech" || error === "aborted") return; // onend follows
      reject(new SpeechError(REASONS[error] ?? "speech"));
    };
    // Safari does not always mark the last words as final, so whatever was heard counts.
    recognition.onend = () => resolve(stopped ? "" : words);
    try { recognition.start(); } catch { reject(new SpeechError("speech")); }
  });
  return { heard, stop() { stopped = true; recognition.abort(); } };
}

/** Phones only speak after a tap, so call this from one before the first speak(). */
export function unlock() {
  if (!synth) return;
  const silent = new SpeechSynthesisUtterance(" ");
  silent.volume = 0;
  synth.speak(silent);
}

let ready;
/** Some browsers load their voices a moment after the page. */
function voices() {
  ready ??= new Promise((resolve) => {
    if (!synth || synth.getVoices().length) return resolve();
    synth.addEventListener("voiceschanged", resolve, { once: true });
    setTimeout(resolve, 1500);
  });
  return ready.then(() => synth?.getVoices() ?? []);
}

/** The best voice for a language such as te-IN. Null if there is none, and undefined if the browser does not say. */
export async function findVoice(lang) {
  if (!synth) return null;
  const all = await voices();
  if (!all.length) return undefined;
  const tag = (voice) => voice.lang.replace("_", "-").toLowerCase();
  const score = (voice) => (tag(voice) === lang.toLowerCase() ? 4 : 0) + (/natural/i.test(voice.name) ? 2 : 0) + (/google/i.test(voice.name) ? 1 : 0);
  const language = lang.slice(0, 2).toLowerCase();
  return all.filter((v) => tag(v).split("-")[0] === language).sort((a, b) => score(b) - score(a))[0] ?? null;
}

/** Text as it should be read out: "₹" is read as rupees, and references letter by letter. */
export function speakable(text) {
  return text
    .replace(/[*_#`]/g, "")
    .replace(/\b(?:INR|Rs\.?)\s*(?=\d)/gi, "₹")
    .replace(/\b(?:FZ|HH)[A-Z0-9]{7}\b/g, (reference) => [...reference].join(" "));
}

/** Split text into sentences, and long sentences at a comma or space. */
export function pieces(text) {
  return text.split(/(?<=[.!?।])\s+|\n+/).flatMap((sentence) => {
    const parts = [];
    let rest = sentence.trim();
    while (rest.length > LONGEST) {
      const start = rest.slice(0, LONGEST);
      const cut = Math.max(start.lastIndexOf(", ") + 1, 0) || start.lastIndexOf(" ");
      const end = cut > 0 ? cut : LONGEST;
      parts.push(rest.slice(0, end).trim());
      rest = rest.slice(end).trim();
    }
    return rest ? [...parts, rest] : parts;
  });
}

let turn = 0;
let current; // Chrome can drop an utterance that nothing refers to, and then never says that it ended

/** Read text aloud. Resolves to true when it ends or is stopped, and false if it could not be spoken. */
export async function speak(text, lang) {
  const mine = ++turn;
  const voice = await findVoice(lang);
  if (voice === null) return false;
  synth.cancel();
  for (const piece of pieces(speakable(text))) {
    if (mine !== turn) return true;
    const spoken = await new Promise((resolve) => {
      current = new SpeechSynthesisUtterance(piece);
      current.lang = voice?.lang.replace("_", "-") ?? lang;
      if (voice) current.voice = voice;
      // Some browsers never report the end, so do not wait for ever.
      const timer = setTimeout(() => resolve(true), 6000 + piece.length * 200);
      const finish = (result) => { clearTimeout(timer); resolve(result); };
      current.onend = () => finish(true);
      current.onerror = ({ error }) => finish(error === "interrupted" || error === "canceled");
      synth.speak(current);
    });
    if (!spoken) return false;
  }
  return true;
}

export function stopSpeaking() {
  turn += 1;
  synth?.cancel();
}
