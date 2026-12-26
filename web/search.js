// The fare search from src/farezy/tools.py, for a page that has no server behind it.
// tests/test_web.py checks that both give the same answers.

const NEARBY_KM = 300;
const MAX_OPTIONS = 3;
const MINUTE = 60_000;
const DAY = 1440 * MINUTE;

const dayNumber = (iso) => Date.parse(iso) / DAY;
const isoDay = (number) => new Date(number * DAY).toISOString().slice(0, 10);
export const addDays = (iso, count) => isoDay(dayNumber(iso) + count);

const clocks = {};
/** Wall-clock time in a zone, as if it were UTC. */
function wallTime(utc, zone) {
  clocks[zone] ??= new Intl.DateTimeFormat("en-US", {
    timeZone: zone, hourCycle: "h23", year: "numeric", month: "2-digit",
    day: "2-digit", hour: "2-digit", minute: "2-digit",
  });
  const p = Object.fromEntries(clocks[zone].formatToParts(utc).map((x) => [x.type, x.value]));
  return Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute);
}
const localIso = (utc, zone) => new Date(wallTime(utc, zone)).toISOString().slice(0, 16);
function toUtc(day, time, zone) {
  const wall = Date.parse(`${day}T${time}Z`);
  const guess = wall - (wallTime(wall, zone) - wall);
  return guess + (wall - wallTime(guess, zone));  // corrects a guess that crossed a clock change
}

function distanceKm(a, b) {
  const rad = (deg) => (deg * Math.PI) / 180;
  const h = Math.sin(rad(b.latitude - a.latitude) / 2) ** 2
    + Math.cos(rad(a.latitude)) * Math.cos(rad(b.latitude)) * Math.sin(rad(b.longitude - a.longitude) / 2) ** 2;
  return 2 * 6371 * Math.asin(Math.sqrt(h));
}

const compare = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;

export function createSearch(data) {
  const airports = Object.fromEntries(data.airports.map((a) => [a.iata, a]));
  const firstDay = dayNumber(data.start);

  const inCity = (city) => data.airports.filter((a) => a.city === city);

  function nearby(asked) {
    return data.airports
      .filter((a) => a.country === asked[0].country && !asked.includes(a))
      .map((a) => ({ iata: a.iata, city: a.city, km: Math.round(Math.min(...asked.map((b) => distanceKm(b, a)))) }))
      .filter((a) => a.km <= NEARBY_KM)
      .sort((a, b) => a.km - b.km);
  }

  /** Every flight between these airports that has not left yet, from one day to another. */
  function legs(origins, destinations, from, to, maxStops, now) {
    const found = [];
    for (const flight of data.flights) {
      if (!origins.includes(flight.origin) || !destinations.includes(flight.destination)) continue;
      if (maxStops != null && flight.stops > maxStops) continue;
      const last = Math.min(dayNumber(to) - firstDay, data.days - 1);
      for (let i = Math.max(dayNumber(from) - firstDay, 0); i <= last; i++) {
        const day = isoDay(firstDay + i);
        const departAt = toUtc(day, flight.leaves, airports[flight.origin].timezone);
        if (departAt <= now) continue;
        found.push({
          id: `${flight.origin}${flight.destination}-${day.replaceAll("-", "")}-${flight.number}`,
          flight, day, departAt, price: flight.prices[i], minutes: flight.minutes,
        });
      }
    }
    return found;
  }

  /** Pair each outbound leg with returns between the same airports, 2 hours or more after landing. */
  function trips(out, back) {
    if (!back) return out.map((o) => ({ out: o, back: null, price: o.price, minutes: o.minutes, id: o.id }));
    return out.flatMap((o) => back
      .filter((r) => r.flight.origin === o.flight.destination && r.flight.destination === o.flight.origin
        && r.departAt >= o.departAt + (o.minutes + 120) * MINUTE)
      .map((r) => ({ out: o, back: r, price: o.price + r.price, minutes: o.minutes + r.minutes, id: `${o.id}_${r.id}` })));
  }

  function describe(leg) {
    const { flight } = leg;
    const from = airports[flight.origin];
    const to = airports[flight.destination];
    return {
      ...flight, prices: undefined, price: leg.price,
      originCity: from.city, destinationCity: to.city,
      departs: localIso(leg.departAt, from.timezone),
      arrives: localIso(leg.departAt + leg.minutes * MINUTE, to.timezone),
    };
  }

  function tradeOffs(option, q, distances) {
    const { outbound, inbound } = option;
    const notes = [];
    for (const [verb, leg, asked] of [["Leaves", outbound, q.departDate], ["Returns", inbound, q.returnDate]]) {
      const shift = leg ? dayNumber(leg.departs.slice(0, 10)) - dayNumber(asked) : 0;
      if (shift) notes.push(`${verb} ${plural(Math.abs(shift), "day")} ${shift > 0 ? "later" : "earlier"} than asked`);
    }
    for (const [code, city] of [[outbound.origin, outbound.originCity], [outbound.destination, outbound.destinationCity]]) {
      if (code in distances) notes.push(`Uses ${city} (${code}), ${distances[code]} km from the airport asked for`);
    }
    for (const [label, leg] of [["Outbound", outbound], ["Return", inbound]]) {
      if (!leg) continue;
      if (leg.stops) notes.push(`${label}: ${plural(leg.stops, "stop")}`);
      if (!leg.checkedBagKg) {
        const extra = leg.checkedBagFee ? `, ${data.currency} ${leg.checkedBagFee} per person to add` : "";
        notes.push(`${label}: no checked bag included${extra}`);
      }
      if (leg.changeFee == null) notes.push(`${label}: changes not allowed`);
      if (!leg.refundable) notes.push(`${label}: not refundable`);
    }
    return notes;
  }

  function searchFares(q, now = Date.now()) {
    const origins = inCity(q.origin);
    const destinations = inCity(q.destination);
    let fromCodes = origins.map((a) => a.iata);
    let toCodes = destinations.map((a) => a.iata);

    /** Best options, at most one for each set of airports and airlines. */
    function find(flex, order, limit) {
      const around = (day) => [addDays(day, -flex), addDays(day, flex)];
      const all = trips(
        legs(fromCodes, toCodes, ...around(q.departDate), q.maxStops, now),
        q.returnDate && legs(toCodes, fromCodes, ...around(q.returnDate), q.maxStops, now),
      );
      const second = order === "price" ? "minutes" : "price";
      all.sort((a, b) => a[order] - b[order] || a[second] - b[second] || compare(a.id, b.id));
      const kinds = new Set();
      const best = [];
      for (const trip of all) {
        const { origin, destination, airline } = trip.out.flight;
        const kind = [origin, destination, airline, trip.back?.flight.airline].join();
        if (kinds.has(kind)) continue;
        kinds.add(kind);
        best.push({
          id: trip.id, outbound: describe(trip.out), inbound: trip.back && describe(trip.back),
          pricePerPerson: trip.price, totalPrice: trip.price * q.passengers,
        });
        if (best.length === limit) break;
      }
      return best;
    }

    const [exact] = find(0, "price", 1);
    const distances = {};
    if (q.includeNearby) {
      const nearFrom = nearby(origins).filter((a) => !toCodes.includes(a.iata));
      const nearTo = nearby(destinations).filter((a) => !fromCodes.includes(a.iata));
      // On a short domestic route one airport can be near both ends. Leave it out.
      const only = (list, other) => list.filter((a) => !other.some((b) => b.iata === a.iata));
      const addFrom = only(nearFrom, nearTo);
      const addTo = only(nearTo, nearFrom);
      for (const a of [...addFrom, ...addTo]) distances[a.iata] = a.km;
      fromCodes = [...fromCodes, ...addFrom.map((a) => a.iata)];
      toCodes = [...toCodes, ...addTo.map((a) => a.iata)];
    }

    const options = find(q.flexDays, "price", MAX_OPTIONS);
    const [fastest] = find(q.flexDays, "minutes", 1);
    for (const option of [...options, exact, fastest]) {
      if (!option) continue;
      option.tradeOffs = tradeOffs(option, q, distances);
      option.saving = exact ? Math.max(exact.totalPrice - option.totalPrice, 0) : 0;
    }

    let closestDates = [];
    if (!options.length) {
      const asked = dayNumber(q.departDate);
      const lastDay = isoDay(firstDay + data.days - 1);
      const days = new Set(legs(fromCodes, toCodes, data.start, lastDay, q.maxStops, now).map((l) => l.day));
      closestDates = [...days]
        .sort((a, b) => Math.abs(dayNumber(a) - asked) - Math.abs(dayNumber(b) - asked) || compare(a, b))
        .slice(0, 3).sort();
    }
    return { options, exact: exact ?? null, fastest: fastest ?? null, closestDates };
  }

  /** The lowest price for each departure day in a month (YYYY-MM), one way or for a number of nights. */
  function dailyPrices(q, now = Date.now()) {
    const from = inCity(q.origin).map((a) => a.iata);
    const to = inCity(q.destination).map((a) => a.iata);
    const first = `${q.month}-01`;
    const [year, month] = q.month.split("-").map(Number);
    const last = new Date(Date.UTC(year, month, 0)).toISOString().slice(0, 10);
    const nights = q.tripNights;
    const all = trips(
      legs(from, to, first, last, q.maxStops, now),
      nights && legs(to, from, addDays(first, nights), addDays(last, nights), q.maxStops, now),
    ).filter((t) => !nights || dayNumber(t.back.day) === dayNumber(t.out.day) + nights);
    const daily = new Map();
    for (const t of all) if (!(daily.get(t.out.day)?.price <= t.price)) daily.set(t.out.day, t);
    return [...daily.values()]
      .map((t) => ({ departDate: t.out.day, returnDate: t.back?.day ?? null, pricePerPerson: t.price }))
      .sort((a, b) => compare(a.departDate, b.departDate));
  }

  /** The 5 cheapest departure days in a month, and the median day. */
  function cheapestDates(q, now = Date.now()) {
    const days = dailyPrices(q, now).sort((a, b) => a.pricePerPerson - b.pricePerPerson || compare(a.departDate, b.departDate));
    return { dates: days.slice(0, 5), typicalPrice: days.length ? days[Math.ceil(days.length / 2) - 1].pricePerPerson : null };
  }

  /** The lowest one-way fare between two cities after a day, or null if no flight links them. */
  function lowestFare(origin, destination, after) {
    const flights = data.flights.filter((f) => airports[f.origin].city === origin && airports[f.destination].city === destination);
    let best = null;
    for (const flight of flights) {
      for (let i = Math.max(dayNumber(after) - firstDay + 1, 0); i < data.days; i++) {
        if (!best || flight.prices[i] < best.price) best = { price: flight.prices[i], day: isoDay(firstDay + i) };
      }
    }
    return best && { ...best, minutes: Math.min(...flights.map((f) => f.minutes)) };
  }

  return { searchFares, dailyPrices, cheapestDates, lowestFare };
}
