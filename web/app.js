import { startAccount } from "./account.js";
import { startChat } from "./chat.js";
import { addDays, createSearch } from "./search.js";
import { connect } from "./server.js";
import { el, money, showDate, showLength } from "./ui.js";

const form = document.getElementById("ask");
const fields = form.elements;
const answer = document.getElementById("answer");
const savings = document.getElementById("savings");

// Cities with a picture, and when the weather suits most visitors.
const PLACES = [
  ["Dubai", "Best weather November to March"], ["Singapore", "Warm and humid all year"],
  ["London", "Mildest from May to September"], ["Bangkok", "Coolest from November to February"],
  ["Delhi", "Best weather October to March"], ["Mumbai", "Driest from November to May"],
  ["Hyderabad", "Best weather October to February"],
];

const capitalFirst = (text) => text[0].toUpperCase() + text.slice(1);

/** Thousands of rupees, short enough for a calendar day on a phone. */
const compact = (amount) => `${(amount / 1000).toFixed(amount < 99_950 ? 1 : 0)}k`;

function picture(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `#${name}`);
  svg.setAttribute("aria-hidden", "true");
  svg.append(use);
  return svg;
}

/** Labelled bars, each as wide as its share of the largest. The cheapest is highlighted. */
function bars(rows) {
  const top = Math.max(...rows.map((r) => r.value));
  const low = Math.min(...rows.map((r) => r.value));
  return rows.map(({ label, value }) => {
    const line = el("i");
    line.style.width = `${(value / top) * 100}%`;
    return el("div", { className: value === low ? "bar low" : "bar" },
      el("div", {}, el("span", {}, label), el("strong", {}, money(value))), line);
  });
}

function showLeg(leg) {
  const end = (when, city, code, extra = "") => el("div", {},
    el("div", { className: "time" }, when.slice(11)),
    el("div", {}, `${city} ${code}`),
    el("div", { className: "minor" }, showDate(when) + extra));
  return el("div", { className: "leg" },
    end(leg.departs, leg.originCity, leg.origin),
    el("div", { className: "path" },
      showLength(leg.minutes),
      el("div", { className: leg.stops ? "line stops" : "line" }, picture("plane")),
      `${leg.stops ? `${leg.stops} stop` : "Direct"}, ${leg.airline}`),
    end(leg.arrives, leg.destinationCity, leg.destination));
}

function showRules(option) {
  const legs = [option.outbound, option.inbound].filter(Boolean);
  const row = (label, value) => el("tr", {}, el("th", { scope: "row" }, label), ...legs.map((leg) => el("td", {}, value(leg))));
  return el("details", { className: "rules" },
    el("summary", {}, "Bags, changes and refunds"),
    el("table", {},
      el("thead", {}, el("tr", {}, el("th", {}, "Per person"), el("th", { scope: "col" }, "Going"), option.inbound ? el("th", { scope: "col" }, "Coming back") : "")),
      el("tbody", {},
        row("Hand luggage", (leg) => `${leg.cabinBagKg} kg`),
        row("Checked bag", (leg) => (leg.checkedBagKg ? `${leg.checkedBagKg} kg included` : leg.checkedBagFee ? `${money(leg.checkedBagFee)} to add` : "Not included")),
        row("Change fee", (leg) => (leg.changeFee == null ? "No changes" : leg.changeFee ? money(leg.changeFee) : "Free")),
        row("Refund", (leg) => (leg.refundable ? "Refundable" : "Not refundable")))));
}

function showOption(option, tag, passengers) {
  // Bags and rules have their own table, so only the date and airport changes are listed here.
  const moved = option.tradeOffs.filter((note) => /^(Leaves|Returns|Uses) /.test(note));
  return el("article", { className: tag.startsWith("Cheapest") ? "ticket best" : "ticket" },
    el("div", { className: "trip" },
      el("div", { className: "tag" }, tag),
      showLeg(option.outbound), option.inbound ? showLeg(option.inbound) : "",
      moved.length ? el("p", { className: "note" }, `${moved.join(". ")}.`) : "",
      showRules(option)),
    el("div", { className: "stub" },
      el("div", { className: "price" }, money(option.totalPrice)),
      el("div", {}, passengers > 1 ? `total, ${money(option.pricePerPerson)} each` : "total"),
      option.saving ? el("div", { className: "saving" }, `Saves ${money(option.saving)}`) : ""));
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
  const { searchFares, dailyPrices, cheapestDates, lowestFare } = createSearch(data);
  const lastDay = addDays(data.start, data.days - 1);
  const today = [new Date().toLocaleDateString("en-CA"), data.start].sort()[1];

  const cities = [...new Set(data.airports.map((a) => a.city))].sort();
  for (const name of ["origin", "destination"]) fields[name].append(...cities.map((c) => new Option(c)));
  for (let n = 1; n <= 9; n++) fields.passengers.append(new Option(n === 1 ? "1 person" : `${n} people`, n));
  document.getElementById("account-airport").append(...data.airports
    .toSorted((a, b) => a.city.localeCompare(b.city)).map((a) => new Option(`${a.city}, ${a.name} (${a.iata})`, a.iata)));
  const home = data.airports.find((a) => a.iata === server?.profile?.home_airport)?.city;
  fields.origin.value = home ?? "Hyderabad";
  fields.destination.value = home === "Dubai" ? "Hyderabad" : "Dubai";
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
      const nights = nightsOf(q);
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

  const nightsOf = (q) => (q.returnDate ? (Date.parse(q.returnDate) - Date.parse(q.departDate)) / 86_400_000 : null);

  function showSavings(q) {
    const cheapest = (change) => searchFares({ ...q, flexDays: 0, includeNearby: false, ...change }).options[0]?.totalPrice;
    const flexDays = q.flexDays || 3;
    const by = `${flexDays} day${flexDays === 1 ? "" : "s"}`;
    const rows = [
      { label: "Exactly as asked", value: cheapest({}) },
      { label: "Nearby airports", value: cheapest({ includeNearby: true }) },
      { label: `Dates moved up to ${by}`, value: cheapest({ flexDays }) },
      { label: "Both", value: cheapest({ flexDays, includeNearby: true }) },
    ].filter((r) => r.value);
    savings.hidden = rows.length < 2;
    if (savings.hidden) return;
    const saved = Math.max(...rows.map((r) => r.value)) - Math.min(...rows.map((r) => r.value));
    savings.replaceChildren(
      el("h2", {}, saved ? `Being flexible can save ${money(saved)}` : "Your plan is already the cheapest"),
      ...bars(rows),
      el("p", { className: "minor" }, `Lowest total, ${q.origin} to ${q.destination}. Count the cost of getting to another airport too.`));
  }

  let asked;
  let shownMonth;
  function showMonth() {
    const q = { ...asked, month: shownMonth, tripNights: nightsOf(asked) };
    const days = dailyPrices(q);
    const { dates, typicalPrice } = cheapestDates(q);
    const nights = q.tripNights ? `, ${q.tripNights} night${q.tripNights === 1 ? "" : "s"}` : q.returnDate ? ", back the same day" : ", one way";
    const byId = (id) => document.getElementById(id);
    byId("month-name").textContent = `Cheapest days in ${showDate(`${shownMonth}-01`, { month: "long", year: "numeric" })}`;
    byId("month-about").textContent = `${q.origin} to ${q.destination}${nights}, in rupees per person (18.5k is ₹18,500). Pick a day to see its flights.`;
    byId("earlier").disabled = shownMonth <= today.slice(0, 7);
    byId("later").disabled = shownMonth >= lastDay.slice(0, 7);

    const prices = days.map((d) => d.pricePerPerson).sort((a, b) => a - b);
    const lowest = dates.at(-1)?.pricePerPerson;
    const high = prices[Math.floor(prices.length * 0.7)];
    const byDay = new Map(days.map((d) => [d.departDate, d]));
    const cells = [];
    for (let day = `${shownMonth}-01`; day.startsWith(shownMonth); day = addDays(day, 1)) {
      const d = byDay.get(day);
      const number = String(Number(day.slice(8)));
      if (!d) { cells.push(el("span", {}, number)); continue; }
      const level = d.pricePerPerson <= lowest ? "low" : d.pricePerPerson >= high ? "high" : "";
      const cell = el("button", { type: "button", className: level, ariaLabel: `${showDate(day)}, ${money(d.pricePerPerson)}`, ariaPressed: String(day === asked.departDate),
        onclick: () => { retry({ departDate: day, ...(d.returnDate && { returnDate: d.returnDate }) }); goToAnswer(); } },
      el("small", {}, number), el("b", {}, compact(d.pricePerPerson)));
      cells.push(cell);
    }
    cells[0].style.gridColumnStart = (new Date(`${shownMonth}-01`).getUTCDay() + 6) % 7 + 1;
    byId("days").replaceChildren(...cells);

    if (!days.length) return byId("pattern").replaceChildren(el("p", {}, "No sample flights on this route this month."));
    const weekdays = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((label, i) => {
      const some = days.filter((d) => (new Date(d.departDate).getUTCDay() + 6) % 7 === i).map((d) => d.pricePerPerson);
      return { label, value: some.length ? Math.round(some.reduce((a, b) => a + b, 0) / some.length) : 0 };
    }).filter((r) => r.value);
    byId("pattern").replaceChildren(
      el("div", { className: "figure" }, money(prices[0])),
      el("p", {}, `on ${showDate(dates[0].departDate)}, the lowest this month. A typical day costs ${money(typicalPrice)}.`),
      el("h3", {}, "Average by day you leave"), ...bars(weekdays));
  }
  function moveMonth(step) {
    const [year, month] = shownMonth.split("-").map(Number);
    shownMonth = new Date(Date.UTC(year, month - 1 + step)).toISOString().slice(0, 7);
    showMonth();
  }
  document.getElementById("earlier").addEventListener("click", () => moveMonth(-1));
  document.getElementById("later").addEventListener("click", () => moveMonth(1));

  function showPlaces(origin) {
    const cards = PLACES.filter(([city]) => city !== origin)
      .map(([city, weather]) => ({ city, weather, fare: lowestFare(origin, city, today) }))
      .filter((c) => c.fare).slice(0, 6);
    document.getElementById("places").hidden = !cards.length;
    document.getElementById("places-title").textContent = `Where to next from ${origin}?`;
    document.getElementById("cards").replaceChildren(...cards.map(({ city, weather, fare }, i) =>
      el("button", { type: "button", className: `card p${i % 4}`, onclick: () => { retry({ destination: city }); goToAnswer(); } },
        el("span", { className: "poster" }, picture(city)),
        el("span", { className: "about" },
          el("span", { className: "name" }, city), el("span", { className: "price" }, money(fare.price)),
          el("span", { className: "minor" }, `From ${showLength(fare.minutes)}. Lowest on ${showDate(fare.day)}.`),
          el("span", { className: "minor" }, weather)))));
  }

  function goToAnswer() {
    answer.focus({ preventScroll: true });
    document.getElementById("fares").scrollIntoView();
  }

  function run() {
    const q = readForm();
    const { options, exact, fastest, closestDates } = searchFares(q);
    asked = q;
    shownMonth = q.departDate.slice(0, 7);
    showMonth();
    showSavings(q);
    showPlaces(q.origin);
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
    goToAnswer();
  });
  document.getElementById("faq").append(...data.faq.map((f) => el("details", {}, el("summary", {}, f.question), el("p", {}, f.answer))));
  document.getElementById("notice").textContent = `The airlines, flights and prices in the search on this page are invented. The chat may name real airlines, but its prices are not real either. Sample fares made on ${showDate(data.start, { day: "numeric", month: "long", year: "numeric" })}. Round trips are two one-way fares added together.`;
  tidyForm();
  run();
}

// The header picks up the tagline when the large one leaves the screen.
new IntersectionObserver(([title]) => {
  document.getElementById("header").classList.toggle("scrolled", !title.isIntersecting);
}, { rootMargin: "-72px 0px 0px" }).observe(document.getElementById("title"));

// The chat needs a server, so its buttons stay hidden on a page that was built without one.
const api = document.querySelector("meta[name=farezy-api]").content;
const server = api ? connect(api === "." ? "" : api) : null;
if (server) startChat(server);
const googleClientId = document.querySelector("meta[name=farezy-google]").content;
if (server && googleClientId) startAccount(server, googleClientId);

try {
  const response = await fetch("fares.json");
  if (!response.ok) throw new Error(`fares.json: ${response.status}`);
  start(await response.json());
} catch (error) {
  console.error(error);
  answer.replaceChildren(el("p", {}, "The sample fares did not load. Please reload the page."));
}
