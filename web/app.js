import { addDays, createSearch } from "./search.js";

const form = document.getElementById("ask");
const fields = form.elements;
const answer = document.getElementById("answer");
const month = document.getElementById("month");

/** Make an element. Text is always set as text, never as HTML. */
function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c) => c != null && c !== ""));
  return node;
}

const money = (amount) => new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(amount);
const showDate = (iso, options = { weekday: "short", day: "numeric", month: "short" }) =>
  new Intl.DateTimeFormat("en-GB", { ...options, timeZone: "UTC" }).format(new Date(`${iso.slice(0, 10)}T00:00Z`));
const showLength = (minutes) => `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, "0")}m`;
const capitalFirst = (text) => text[0].toUpperCase() + text.slice(1);

function showLeg(leg) {
  const nextDay = leg.arrives.slice(0, 10) !== leg.departs.slice(0, 10);
  return el("div", { className: "leg" },
    el("div", { className: "day" }, showDate(leg.departs)),
    el("div", {},
      el("div", { className: "times" },
        `${leg.departs.slice(11)} ${leg.originCity} (${leg.origin}) to ${leg.arrives.slice(11)} ${leg.destinationCity} (${leg.destination})${nextDay ? ", next day" : ""}`),
      el("div", { className: "minor" },
        `${leg.airline}, ${showLength(leg.minutes)}, ${leg.stops ? `${leg.stops} stop` : "direct"}`)));
}

function showOption(option, tag, passengers) {
  return el("article", { className: "option" },
    el("div", { className: "tag" }, tag),
    el("div", {}, showLeg(option.outbound), option.inbound ? showLeg(option.inbound) : ""),
    el("div", { className: "cost" },
      el("div", { className: "price" }, money(option.totalPrice)),
      el("div", { className: "minor" }, passengers > 1 ? `total, ${money(option.pricePerPerson)} each` : "total"),
      option.saving ? el("div", { className: "saving" }, `Saves ${money(option.saving)}`) : ""),
    option.tradeOffs.length
      ? el("details", { className: "notes", open: tag === "Cheapest" },
        el("summary", {}, "What to know about this fare"),
        el("ul", {}, ...option.tradeOffs.map((note) => el("li", {}, note.replace(/INR (\d+)/, (_, n) => money(n))))))
      : "");
}

function button(label, onclick) {
  return el("button", { type: "button", className: "plain", onclick }, ...[label].flat());
}

function leadSentence(best, exact) {
  const { outbound, inbound } = best;
  const airline = inbound && inbound.airline !== outbound.airline ? `${outbound.airline} and ${inbound.airline}` : outbound.airline;
  const start = `The cheapest I found is ${money(best.totalPrice)} with ${airline}.`;
  if (!exact) return `${start} Nothing matches your exact dates and airports.`;
  if (best.saving) return `${start} That saves ${money(best.saving)} compared with ${money(exact.totalPrice)} on your exact dates and airports.`;
  return `${start} Your exact dates and airports are already the best price.`;
}

function start(data) {
  const { searchFares, cheapestDates } = createSearch(data);
  const lastDay = addDays(data.start, data.days - 1);
  const today = [new Date().toLocaleDateString("en-CA"), data.start].sort()[1];

  const cities = [...new Set(data.airports.map((a) => a.city))].sort();
  for (const name of ["origin", "destination"]) fields[name].append(...cities.map((c) => new Option(c)));
  for (let n = 1; n <= 9; n++) fields.passengers.append(new Option(n === 1 ? "1 person" : `${n} people`, n));
  fields.origin.value = "Hyderabad";
  fields.destination.value = "Dubai";
  fields.departDate.value = addDays(today, 28);
  fields.returnDate.value = addDays(today, 35);
  for (const name of ["departDate", "returnDate"]) Object.assign(fields[name], { min: today, max: lastDay });

  let previous = fields.origin.value;
  function tidyForm(event) {
    const { origin, destination, departDate, returnDate, trip } = fields;
    if (origin.value === destination.value) {
      // Picking the same city twice swaps the two.
      if (event?.target === origin) destination.value = previous; else origin.value = previous;
    }
    returnDate.hidden = returnDate.disabled = trip.value === "oneway";
    returnDate.min = departDate.value || today;
    if (returnDate.value && returnDate.value < returnDate.min) returnDate.value = returnDate.min;
  }
  for (const name of ["origin", "destination"]) {
    fields[name].addEventListener("focus", () => { previous = fields[name].value; });
  }
  form.addEventListener("change", (event) => {
    tidyForm(event);
    if (event.target.name === "origin" || event.target.name === "destination") previous = event.target.value;
  });

  const readForm = () => ({
    origin: fields.origin.value, destination: fields.destination.value,
    departDate: fields.departDate.value,
    returnDate: fields.trip.value === "return" ? fields.returnDate.value : null,
    flexDays: Number(fields.flexDays.value), includeNearby: fields.includeNearby.checked,
    maxStops: fields.direct.checked ? 0 : null, passengers: Number(fields.passengers.value),
  });

  /** Change the form, then search again. */
  function retry(changes) {
    for (const [name, value] of Object.entries(changes)) {
      if (typeof value === "boolean") fields[name].checked = value; else fields[name].value = value;
    }
    tidyForm();
    run();
  }

  function showNothing(q, closestDates) {
    const tips = closestDates.map((day) => button(`Try ${showDate(day)}`, () => {
      const nights = q.returnDate ? (Date.parse(q.returnDate) - Date.parse(q.departDate)) / 86_400_000 : 0;
      retry({ departDate: day, ...(q.returnDate && { returnDate: [addDays(day, nights), lastDay].sort()[0] }) });
    }));
    const works = (change) => searchFares({ ...q, ...change }).options.length > 0;
    if (!q.includeNearby && works({ includeNearby: true })) tips.unshift(button("Include nearby airports", () => retry({ includeNearby: true })));
    if (q.maxStops === 0 && works({ maxStops: null })) tips.unshift(button("Allow stops", () => retry({ direct: false })));
    answer.replaceChildren(
      el("h2", {}, `No sample fares from ${q.origin} to ${q.destination}`),
      el("p", { className: "lead" }, tips.length
        ? "Nothing matches those choices. These changes may help:"
        : "The sample data does not cover this trip. Hyderabad, Bengaluru, Chennai, Mumbai and Delhi have the most routes."),
      el("div", { className: "buttons" }, ...tips));
  }

  function showMonth(q) {
    const nights = q.returnDate ? (Date.parse(q.returnDate) - Date.parse(q.departDate)) / 86_400_000 : null;
    const { dates, typicalPrice } = cheapestDates({ ...q, month: q.departDate.slice(0, 7), tripNights: nights });
    month.hidden = !dates.length;
    const name = showDate(q.departDate, { month: "long", year: "numeric" });
    const length = nights ? ` for ${nights} night${nights === 1 ? "" : "s"}` : "";
    month.replaceChildren(
      el("h2", {}, `Cheapest days in ${name}`),
      el("p", {}, `${q.origin} to ${q.destination}${length}, per person. A typical day costs ${money(typicalPrice ?? 0)}.`),
      el("div", { className: "buttons" }, ...dates.map((d) =>
        button([money(d.pricePerPerson), el("span", {}, showDate(d.departDate))],
          () => { retry({ departDate: d.departDate, ...(d.returnDate && { returnDate: d.returnDate }) }); answer.focus(); }))));
  }

  function run() {
    const q = readForm();
    const { options, exact, fastest, closestDates } = searchFares(q);
    showMonth(q);
    if (!options.length) return showNothing(q, closestDates);
    const rows = options.map((o, i) => [o, [i === 0 && "cheapest", o.id === exact?.id && "your exact dates", o.id === fastest.id && "fastest"]]);
    if (exact && !options.some((o) => o.id === exact.id)) rows.push([exact, ["your exact dates", exact.id === fastest.id && "fastest"]]);
    if (!rows.some(([o]) => o.id === fastest.id)) rows.push([fastest, ["fastest"]]);
    answer.replaceChildren(
      el("h2", {}, `${q.origin} to ${q.destination}`),
      el("p", { className: "lead" }, leadSentence(options[0], exact)),
      ...rows.map(([o, tags]) => showOption(o, capitalFirst(tags.filter(Boolean).join(", ") || "another choice"), q.passengers)));
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    run();
    answer.focus({ preventScroll: true });
    answer.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "nearest" });
  });
  document.getElementById("faq").append(...data.faq.map((f) => el("details", {}, el("summary", {}, f.question), el("p", {}, f.answer))));
  document.getElementById("notice").textContent = `Sample fares made on ${showDate(data.start, { day: "numeric", month: "long", year: "numeric" })}. Round trips are two one-way fares added together.`;
  tidyForm();
  run();
}

try {
  const response = await fetch("fares.json");
  if (!response.ok) throw new Error(`fares.json: ${response.status}`);
  start(await response.json());
} catch (error) {
  console.error(error);
  answer.replaceChildren(el("p", {}, "The sample fares did not load. Please reload the page."));
}
