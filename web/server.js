// Calls to the chat server, and the traveler who is signed in on this device.

import { LANGUAGES } from "./languages.js";

const WAKE_LIMIT = 120_000; // a free server that has been idle takes about a minute to start
const REPLY_LIMIT = 120_000;
const SPEECH_LIMIT = 45_000;
const ACCOUNT_LIMIT = 30_000;

const pause = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });

export class ServerError extends Error {}

const STORED = "farezy-session";

/** The session saved on this device: a token and a copy of the profile, so the page need not wait for the server. */
function storedSession() {
  try {
    const session = JSON.parse(localStorage.getItem(STORED));
    return session?.token && session.profile ? session : null;
  } catch {
    return null; // storage is blocked or damaged
  }
}

/** The server at this address. An empty address means the page's own. Throws a ServerError named after the problem. */
export function connect(api) {
  let chatId = null;
  let session = storedSession();
  let changed = () => {};

  function keep(next) {
    session = next;
    try {
      if (next) localStorage.setItem(STORED, JSON.stringify(next)); else localStorage.removeItem(STORED);
    } catch { /* storage is blocked, so the session lasts until the page closes */ }
    changed();
  }

  const signature = () => (session ? { Authorization: `Bearer ${session.token}` } : {});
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

  /** One call about the account. The session ends here if the server no longer knows it. */
  async function account(method, path, body) {
    await wake();
    let response;
    let answer;
    try {
      response = await fetch(`${api}/api/${path}`, {
        method, headers: { ...signature(), ...(body && { "Content-Type": "application/json" }) },
        body: body && JSON.stringify(body), signal: AbortSignal.timeout(ACCOUNT_LIMIT),
      });
      answer = response.status === 204 ? null : await response.json();
    } catch {
      waking = null;
      throw new ServerError("unavailable");
    }
    if (response.ok) return answer;
    if (answer.error === "signed_out") keep(null);
    throw new ServerError(answer.error ?? (response.status === 422 ? "bad_profile" : "unavailable"));
  }

  /** Resolves when the server is running. After a failure, the next call tries again. */
  function wake() {
    waking ??= knock().catch((error) => { waking = null; throw error; });
    return waking;
  }

  return {
    wake,
    /** The signed-in traveler's profile, or null. */
    get profile() { return session?.profile ?? null; },
    /** Call this function whenever the profile changes. */
    onProfile(callback) { changed = callback; },
    async signIn(credential) { keep(await account("POST", "sign-in", { credential })); },
    async loadProfile() { keep({ ...session, profile: await account("GET", "profile") }); },
    async saveProfile(profile) { keep({ ...session, profile: await account("PUT", "profile", profile) }); },
    async signOut() { await account("POST", "sign-out"); keep(null); },
    async deleteProfile() { await account("DELETE", "profile"); keep(null); },
    async send(text, spoken, lang) {
      await wake();
      let response;
      let body;
      try {
        response = await fetch(`${api}/api/chat`, {
          method: "POST", headers: { "Content-Type": "application/json", ...signature() },
          body: JSON.stringify({ text, spoken, lang, chat_id: chatId }), signal: AbortSignal.timeout(REPLY_LIMIT),
        });
        body = await response.json();
      } catch {
        waking = null; // it may have gone to sleep
        throw new ServerError("unavailable");
      }
      if (body.error === "chat_not_found") chatId = null;
      if (body.error === "signed_out" && session) { // the session is over, so go on as a guest
        keep(null);
        return this.send(text, spoken, lang);
      }
      if (!response.ok) throw new ServerError(body.error in LANGUAGES["en-IN"] ? body.error : "unavailable");
      chatId = body.chat_id;
      return body;
    },
    /** The words in a recording and their language. "auto" finds the language, and `current` is the one spoken so far. */
    async transcribe(recording, lang, current) {
      await wake();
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
