// Listening and speaking. Only this file knows which speech service is in use.
//
// It uses the browser's own speech features, which are free and need no key. Where those are missing, it records
// the person and plays sound, and the chat's server turns one into the other.

const Recognition = window.SpeechRecognition ?? window.webkitSpeechRecognition;
const synth = window.speechSynthesis;
const LONGEST = 140; // characters. Chrome cuts off its online voices after about 14 seconds.

export const canRecord = Boolean(window.MediaRecorder && window.AudioContext && navigator.mediaDevices?.getUserMedia);
const isApple = /Apple/.test(navigator.vendor); // Safari, and every browser on an iPhone
const APPLE_LISTENS = ["en", "hi"]; // the languages of this page that Apple's dictation knows
const unsupported = new Set(); // languages in which the browser's own listening has failed

export const canListen = Boolean(Recognition) || canRecord;

/** Whether listening in this language records the person and sends the recording to the server. */
export function records(lang) {
  if (!canRecord) return false;
  return !Recognition || unsupported.has(lang) || (isApple && !APPLE_LISTENS.includes(lang.slice(0, 2)));
}

/** Record from now on, because the browser cannot listen in this language. Returns false if that changes nothing. */
export function recordInstead(lang) {
  if (!canRecord || records(lang)) return false;
  unsupported.add(lang);
  return true;
}

/** Why listening failed: "microphone", "network", "language" or "speech". */
export class SpeechError extends Error {}
const REASONS = {
  "not-allowed": "microphone", "audio-capture": "microphone",
  network: "network", "language-not-supported": "language", "service-not-allowed": "language",
};

/**
 * Listen until the person pauses. `heard` resolves to what they said, or "" if they said nothing.
 * onWords gets the words so far. stop() ends early and drops them.
 * transcribe(recording) returns the words in a recording, for languages where records(lang) is true.
 * With no language, it always records, because browsers cannot tell which one is spoken.
 */
export function listen(lang, onWords, transcribe) {
  return !lang || records(lang) ? recordSpeech(onWords, transcribe) : recognize(lang, onWords);
}

function recognize(lang, onWords) {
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

const LONGEST_TURN = 30_000; // milliseconds
const PATIENCE = 8_000; // how long to wait for the first word
const PAUSE = 1_500; // a silence this long ends the turn
const SOFTEST = 0.012; // loudness of quiet speech, from 0 to 1

let sound; // one AudioContext, because phones only allow it to start in a tap
const soundContext = () => (sound ??= new AudioContext());

function recordSpeech(onWords, transcribe) {
  let stopped = false;
  let finish = () => {};
  const heard = (async () => {
    let microphone;
    try {
      microphone = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    } catch {
      throw new SpeechError("microphone");
    }
    try {
      const spoke = !stopped && await recordTurn(microphone, (stop) => { finish = stop; });
      microphone.getTracks().forEach((track) => track.stop());
      if (stopped || !spoke) return "";
      onWords("…");
      const words = await transcribe(spoke);
      if (!stopped && words) onWords(words);
      return stopped ? "" : words;
    } finally {
      microphone.getTracks().forEach((track) => track.stop());
    }
  })();
  return { heard, stop() { stopped = true; finish(); } };
}

/** Record until the person has spoken and paused. Returns null if they said nothing. */
async function recordTurn(microphone, onStart) {
  const context = soundContext();
  await context.resume();
  const source = context.createMediaStreamSource(microphone);
  const meter = context.createAnalyser();
  meter.fftSize = 2048;
  source.connect(meter);
  const type = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus"].find((t) => MediaRecorder.isTypeSupported(t));
  if (!type) throw new SpeechError("speech");
  const recorder = new MediaRecorder(microphone, { mimeType: type, audioBitsPerSecond: 32_000 });
  const chunks = [];
  const samples = new Float32Array(meter.fftSize);
  let background = 1; // the quietest moment so far
  let loudFor = 0;
  let spoke = false;
  const started = performance.now();
  let lastLoud = started;
  try {
    await new Promise((resolve, reject) => {
      recorder.ondataavailable = ({ data }) => chunks.push(data);
      recorder.onstop = resolve;
      recorder.onerror = () => reject(new SpeechError("speech"));
      const stop = () => { clearInterval(timer); if (recorder.state !== "inactive") recorder.stop(); };
      const timer = setInterval(() => {
        meter.getFloatTimeDomainData(samples);
        const level = Math.sqrt(samples.reduce((sum, s) => sum + s * s, 0) / samples.length);
        const now = performance.now();
        background = Math.min(background, Math.max(level, 0.001));
        loudFor = level > Math.max(SOFTEST, Math.min(background * 3, 0.05)) ? loudFor + 1 : 0;
        if (loudFor) lastLoud = now;
        if (loudFor >= 3) spoke = true; // a click or a knock is shorter
        if (now - started > LONGEST_TURN || now - lastLoud > (spoke ? PAUSE : PATIENCE)) stop();
      }, 50);
      onStart(stop);
      recorder.start();
    });
  } finally {
    source.disconnect();
  }
  return spoke ? new Blob(chunks, { type: type.split(";")[0] }) : null;
}

/** Phones only speak after a tap, so call this from one before the first speak(). */
export function unlock() {
  if (window.AudioContext) soundContext().resume();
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

let playing;

/** Play a sound file that is still loading, for a language without a voice. Resolves like speak(). */
export async function play(loading) {
  const mine = ++turn;
  try {
    const file = await loading;
    if (mine !== turn) return true;
    const context = soundContext();
    const buffer = await context.decodeAudioData(file);
    await context.resume();
    if (mine !== turn) return true;
    playing = context.createBufferSource();
    playing.buffer = buffer;
    playing.connect(context.destination);
    await new Promise((resolve) => {
      playing.onended = resolve;
      setTimeout(resolve, (buffer.duration + 2) * 1000); // in case the sound is blocked
      playing.start();
    });
    return true;
  } catch {
    return mine !== turn;
  }
}

export function stopSpeaking() {
  turn += 1;
  synth?.cancel();
  playing?.stop();
}
