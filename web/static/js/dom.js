// Building blocks for the page. Everything becomes text through textContent or
// attributes, never through innerHTML: headlines and company names come from
// other websites and must not be able to change the page.

const SVG = "http://www.w3.org/2000/svg";

function fill(el, props, kids) {
  for (const [key, value] of Object.entries(props ?? {})) {
    if (value == null || value === false) continue;
    if (key === "class") el.setAttribute("class", value);
    else if (key === "style") for (const [name, v] of Object.entries(value)) el.style.setProperty(name, v);
    else if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else el.setAttribute(key, value === true ? "" : value);
  }
  el.append(...kids.flat(Infinity).filter((k) => k != null && k !== false && k !== ""));
  return el;
}

export const h = (tag, props, ...kids) => fill(document.createElement(tag), props, kids);
export const s = (tag, props, ...kids) => fill(document.createElementNS(SVG, tag), props, kids);

// ── numbers and dates, the Indian way ─────────────────────────────────────
const money = (digits) => new Intl.NumberFormat("en-IN", { minimumFractionDigits: digits, maximumFractionDigits: digits });
const whole = money(0);
const paise = money(2);
const known = (n) => typeof n === "number" && Number.isFinite(n);

/** ₹1,23,456 for big amounts, ₹350.50 for small ones. A missing number is a dash. */
export function rupees(n, { exact = false } = {}) {
  if (!known(n)) return "–";
  const size = Math.abs(n);
  const text = (exact || size < 1000 ? paise : whole).format(size);
  return `${n < 0 ? "−" : ""}₹${text}`;
}

/** An amount where paise would only be noise: totals, gains, tax. */
export const roughly = (n) => (known(n) ? `${n < 0 ? "−" : ""}₹${whole.format(Math.abs(n))}` : "–");
export const signedRupees = (n) => (known(n) ? `${n < 0 ? "−" : "+"}₹${whole.format(Math.abs(n))}` : "–");

export function crore(n) {
  if (!known(n)) return "–";
  if (n >= 100000) return `₹${paise.format(n / 100000)} lakh cr`;
  return `₹${whole.format(n)} cr`;
}

export function percent(n, { sign = false, digits = 1 } = {}) {
  if (!known(n)) return "–";
  const text = Math.abs(n).toFixed(digits);
  const zero = Number(text) === 0;
  return `${zero ? "" : n < 0 ? "−" : sign ? "+" : ""}${text}%`;
}

export const number = (n, digits = 1) => (known(n) ? n.toLocaleString("en-IN", { maximumFractionDigits: digits }) : "–");
export const plural = (n, one, many = `${one}s`) => `${whole.format(n)} ${n === 1 ? one : many}`;

export function day(iso, { year = true } = {}) {
  if (!iso) return "–";
  const d = new Date(`${String(iso).slice(0, 10)}T12:00:00`);
  if (Number.isNaN(d.getTime())) return "–";
  return d.toLocaleDateString("en-GB", { day: "numeric", month: "short", ...(year ? { year: "numeric" } : {}) });
}

export function clock(iso) {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });
}

/** Today in the browser's own calendar, as YYYY-MM-DD. */
export function today() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

export function heldFor(days) {
  if (!known(days)) return "";
  if (days < 1) return "bought today";
  if (days < 45) return `held ${plural(days, "day")}`;
  if (days < 365) return `held ${plural(Math.round(days / 30.4), "month")}`;
  const years = Math.round((days / 365.25) * 10) / 10;
  return `held ${years === 1 ? "1 year" : `${years} years`}`;
}

export const moved = (n) => (!known(n) ? "" : Math.abs(n) < 0.05 ? "no change today" : `${n > 0 ? "up" : "down"} ${Math.abs(n).toFixed(1)}% today`);
export const tone = (n) => (!known(n) || n === 0 ? "" : n > 0 ? "up" : "down");
