// The test log page. Everything in the log was typed by somebody, so it is only ever shown as text.
const $ = (id) => document.getElementById(id);
const KEY = "farezy-log-key"; // kept until this tab is closed
let rows = [];

function add(parent, tag, className, text) {
  const element = parent.appendChild(document.createElement(tag));
  if (className) element.className = className;
  if (text) element.textContent = text;
  return element;
}

async function ask(format) {
  const response = await fetch(`api/log?format=${format}`, {
    headers: { Authorization: `Bearer ${sessionStorage.getItem(KEY)}` }, cache: "no-store",
  });
  if (response.ok) return response;
  const { message } = await response.json().catch(() => ({}));
  const problem = new Error(message || "The server did not answer");
  problem.refused = response.status === 401;
  throw problem;
}

const isProblem = (row) => row.outcome !== "ok" || Boolean(row.problem) || / -> (?![1-9]\d* found|done|(FZ|HH)[A-Z0-9]{7}$)/m.test(row.searches || "");
const noFares = (row) => row.kind === "chat" && !row.fares_found;

function showRow(parent, row) {
  const item = add(parent, "div", isProblem(row) ? "row problem" : "row");
  const what = { chat: row.input === "spoken" ? "Spoken message" : "Typed message", listen: "Listening", speak: "Reading aloud" }[row.kind];
  const times = row.kind === "chat"
    ? `${row.total_seconds} s: AI ${row.ai_seconds} s, tools ${row.tool_seconds} s, other ${row.other_seconds} s`
    : `${row.total_seconds} s`;
  add(item, "p", "facts", [new Date(row.at).toLocaleTimeString(), what, row.language, times].filter(Boolean).join(" · "));
  if (row.traveler_said) add(item, "p", "", `${row.kind === "listen" ? "Heard" : "Traveler"}: ${row.traveler_said}`);
  if (row.searches && row.searches !== "none") add(item, "p", "steps", [row.searches, row.fares].filter(Boolean).join("\n"));
  if (row.farezy_answered) add(item, "p", "", `Farezy: ${row.farezy_answered}`);
  const notes = [row.outcome !== "ok" && row.outcome, row.problem].filter(Boolean).join(": ");
  if (notes) add(item, "p", "outcome", notes);
}

function show() {
  const wanted = { all: () => true, problems: isProblem, "no-fares": noFares }[$("show").value];
  const chosen = rows.filter(wanted);
  const chats = rows.filter((row) => row.kind === "chat");
  const times = chats.map((row) => row.total_seconds).sort((a, b) => a - b);
  $("summary").textContent = rows.length
    ? `${chats.length} messages, ${chats.filter((row) => row.fares_found).length} with fares, ${rows.filter(isProblem).length} entries with a problem. `
      + (times.length ? `Half of the answers took ${times[Math.floor((times.length - 1) / 2)]} s or less. ` : "") + `Showing ${chosen.length} of ${rows.length} entries.`
    : "Nothing has been logged yet.";
  $("chats").replaceChildren();
  // Newest chat first, and each chat in the order it happened. A recording has no chat yet, so it stands on its own.
  const groups = new Map();
  for (const row of chosen) {
    const name = row.chat_id || `alone ${row.at}`;
    if (!groups.has(name)) groups.set(name, []);
    groups.get(name).unshift(row);
  }
  for (const group of groups.values()) {
    const box = add($("chats"), "section", "chat");
    add(box, "h2", "", `${group[0].chat_id ? "Chat" : "Recording"}, ${new Date(group[0].at).toLocaleString()}`);
    for (const row of group) showRow(box, row);
  }
}

function close(message = "") {
  sessionStorage.removeItem(KEY);
  rows = [];
  $("chats").replaceChildren();
  $("log").hidden = true;
  $("open").hidden = false;
  $("status").textContent = message;
}

async function run(work) {
  $("status").textContent = "Loading. The first time can take a minute, while the server wakes up.";
  try {
    await work();
    $("status").textContent = "";
  } catch (error) {
    if (error.refused) close(error.message);
    else $("status").textContent = error.message;
  }
}

const load = () => run(async () => {
  ({ rows } = await (await ask("json")).json());
  $("open").hidden = true;
  $("log").hidden = false;
  show();
});

$("open").addEventListener("submit", (event) => {
  event.preventDefault();
  sessionStorage.setItem(KEY, $("key").value.trim());
  $("key").value = "";
  load();
});
$("refresh").addEventListener("click", load);
$("show").addEventListener("change", show);
$("close").addEventListener("click", () => close());
$("download").addEventListener("click", () => run(async () => {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(await (await ask("csv")).blob());
  link.download = `farezy-test-log-${new Date().toISOString().slice(0, 10)}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}));
if (sessionStorage.getItem(KEY)) load();
