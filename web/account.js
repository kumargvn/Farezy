// Signing in with Google, and the profile that is kept for the next visit.

import { LANGUAGES } from "./languages.js";
import { ServerError } from "./server.js";

const GOOGLE = "https://accounts.google.com/gsi/client";
const PROBLEMS = {
  sign_in_failed: "Google did not confirm the sign-in. Please try again.",
  sign_in_unavailable: "Signing in is not working right now. You can still search and chat.",
  signed_out: "Your sign-in has ended. Please sign in again.",
  bad_profile: "Please check your name, and your email or phone number with its country code.",
  too_many_messages: "That was a lot of tries. Please wait a minute.",
  google: "Google's sign-in did not load. Check your connection or ad blocker, then open this again.",
  unavailable: "Farezy can't be reached right now. Please try again in a moment.",
};

let library = null;
/** Load Google's button only when someone wants to sign in. */
function loadGoogle() {
  library ??= new Promise((resolve, reject) => {
    const script = Object.assign(document.createElement("script"), { src: GOOGLE, onload: resolve });
    script.onerror = () => { library = null; script.remove(); reject(new ServerError("google")); };
    document.head.append(script);
  });
  return library;
}

export function startAccount(server, clientId) {
  const byId = (id) => document.getElementById(id);
  const opener = byId("account-open");
  const panel = byId("account");
  const form = byId("account-form");
  const status = byId("account-status");
  const remove = byId("account-delete");
  let edited = false; // whether there are changes that a late answer from the server must not undo
  let ready = false; // whether Google's button is on the page

  function show() {
    const { profile } = server;
    opener.textContent = profile ? profile.name.split(" ")[0] : "Sign in";
    opener.setAttribute("aria-label", profile ? `Your profile, ${profile.name}` : "Sign in");
    byId("account-title").textContent = profile ? "Your profile" : "Sign in to Farezy";
    byId("account-guest").hidden = Boolean(profile);
    form.hidden = !profile;
    remove.textContent = "Delete my profile";
    if (profile && !edited) for (const name of ["name", "contact", "home_airport", "language"]) form.elements[name].value = profile[name] ?? "";
  }

  /** Run one step, with its buttons off, and say how it went. */
  async function step(doing, work, done = "") {
    const buttons = form.querySelectorAll("button");
    // The server may be asleep, and then a step takes about a minute.
    const slow = setTimeout(() => { status.textContent = "Farezy is starting up. This can take a minute."; }, 4000);
    status.textContent = doing;
    for (const button of buttons) button.disabled = true;
    try {
      await work();
      status.textContent = done;
      return true;
    } catch (error) {
      if (!(error instanceof ServerError)) console.error(error);
      status.textContent = PROBLEMS[error.message] ?? PROBLEMS.unavailable;
      return false;
    } finally {
      clearTimeout(slow);
      for (const button of buttons) button.disabled = false;
    }
  }

  async function offerGoogle() {
    if (ready) return;
    try {
      await loadGoogle();
      if (ready) return;
      const { id } = window.google.accounts;
      id.initialize({
        client_id: clientId,
        callback: ({ credential }) => step("Signing you in", () => server.signIn(credential),
          "You're signed in. Add your home airport and language, then save."),
      });
      id.renderButton(byId("account-google"), { theme: "outline", size: "large", shape: "pill", text: "continue_with", width: 280 });
      ready = true;
    } catch (error) {
      if (!(error instanceof ServerError)) console.error(error);
      status.textContent = PROBLEMS.google;
    }
  }

  opener.addEventListener("click", () => {
    status.textContent = "";
    edited = false;
    show();
    panel.showModal();
    server.wake().catch(() => {}); // start the server while the person is still choosing
    if (server.profile) step("", () => server.loadProfile()).then(() => { if (!server.profile) offerGoogle(); });
    else offerGoogle();
  });
  byId("account-close").addEventListener("click", () => panel.close());
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const { name, contact, home_airport: airport, language } = form.elements;
    const profile = { name: name.value, contact: contact.value, home_airport: airport.value || null, language: language.value || null };
    step("Saving", () => server.saveProfile(profile).then(() => { edited = false; show(); }), "Saved. Farezy will use this from your next visit, and in your next chat message.");
  });
  form.addEventListener("input", () => { edited = true; });
  // Reloading also clears the conversation, which matters on a shared computer.
  byId("account-sign-out").addEventListener("click", async () => {
    if (await step("Signing out", () => server.signOut())) window.location.reload();
  });
  remove.addEventListener("click", async () => {
    if (remove.textContent !== "Yes, delete it") {
      remove.textContent = "Yes, delete it";
      status.textContent = "This deletes your saved details. Requests you already sent stay with the travel agent.";
      return;
    }
    if (await step("Deleting", () => server.deleteProfile())) window.location.reload();
  });

  form.elements.language.append(...Object.entries(LANGUAGES).map(([value, { name }]) => new Option(name, value)));
  server.onProfile(show);
  opener.hidden = false;
  show();
}
