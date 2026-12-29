// Pieces that several pages use: the certificate, the stamp, the search box, sheets.

import { h, day, moved, percent, rupees } from "./dom.js";
import { get } from "./api.js";
import { rosette, wave } from "./engrave.js";

export const stockLink = (symbol) => `#/stock/${encodeURIComponent(symbol)}`;

const SIZE = { Big: "Big company", Medium: "Medium-size company", Small: "Small company", Tiny: "Tiny company" };
const SELLING = { Easy: "easy to sell", OK: "fairly easy to sell", Hard: "hard to sell quickly" };
const PARTS = [
  ["company", "Company", (r) => `Healthier than ${r}% of similar companies`],
  ["price", "Price", (r) => `Cheaper than ${r}% of similar companies`],
  ["trend", "Trend", (r) => `Rising more steadily than ${r}% of stocks`],
];

export const sizeWords = (stock) => [SIZE[stock.size], SELLING[stock.selling]].filter(Boolean).join(", ");

export function stamp(says, { date, fresh } = {}) {
  return h("div", { class: `stamp${fresh ? " stamped" : ""}`, "data-says": says }, says, date && h("small", {}, day(date).toUpperCase()));
}

export function points(items, look) {
  const texts = (items ?? []).map((item) => (typeof item === "string" ? item : item?.text)).filter(Boolean);
  return texts.length ? h("ul", { class: `points ${look}` }, texts.map((text) => h("li", {}, text))) : null;
}

export function pillars(stock) {
  return h("div", { class: "parts" }, PARTS.map(([key, title, say]) => {
    const part = stock.pillars?.[key];
    const rank = part?.rank == null ? null : Math.round(part.rank);
    return h("div", { class: "part" },
      h("div", { class: "part-top" }, h("span", {}, title), h("span", {}, part?.label ?? "Not known")),
      h("div", { class: "meter" }, h("i", { style: { width: `${rank ?? 0}%` } })),
      h("p", {}, rank == null ? "StockBot has no answer for this part yet" : say(rank)));
  }));
}

export function certificate(stock, { actions, fresh = false, page = false } = {}) {
  const buy = stock.verdict === "BUY";
  const name = page ? stock.name : h("a", { href: stockLink(stock.symbol) }, stock.name);
  const left = buy
    ? h("div", {}, h("h3", {}, "Why"), points(stock.why, "plus"))
    : h("div", {}, h("h3", {}, "Why not"), points(stock.blockers?.length ? stock.blockers : [stock.headline], "stop"));
  const right = buy
    ? stock.risks?.length > 0 && h("div", {}, h("h3", {}, "Watch out"), points(stock.risks, "minus"))
    : stock.why?.length > 0 && h("div", {}, h("h3", {}, "On the good side"), points(stock.why, "plus"));
  return h("article", { class: "cert", "data-size": stock.size, "aria-label": `${stock.name}: ${stock.verdict}` },
    rosette(stock.symbol), wave(stock.symbol),
    h(page ? "h1" : "h2", { class: "cert-name" }, name),
    h("p", { class: "cert-kind" }, [stock.industry ?? stock.sector, sizeWords(stock)].filter(Boolean).join(". ")),
    stamp(stock.verdict, { date: stock.price_date, fresh }),
    h("div", { class: "cert-price" }, h("b", {}, rupees(stock.price)), h("span", {}, moved(stock.change_1d))),
    h("p", { class: "cert-say" }, stock.headline),
    pillars(stock),
    h("div", { class: "reasons" }, left, right),
    stock.flip && h("p", { class: "flip" }, h("b", {}, buy ? "This becomes DON'T BUY if " : "What would change this: "), buy ? stock.flip[0].toLowerCase() + stock.flip.slice(1) : stock.flip),
    actions && h("div", { class: "actions" }, actions));
}

/** A small strip for one stock. Opens its page, or runs `act`. */
export function slip(stock, { act, current, right, under } = {}) {
  const body = [h("div", {}, h("b", {}, stock.name), h("span", {}, under ?? SIZE[stock.size] ?? stock.symbol)), right != null && h("em", {}, right)];
  return act
    ? h("button", { class: "slip", type: "button", "data-size": stock.size, "aria-current": current && "true", onclick: act }, body)
    : h("a", { class: "slip", "data-size": stock.size, href: stockLink(stock.symbol) }, body);
}

export const word = (says) => h("span", { class: "word", "data-says": says }, says);

let boxes = 0;
export function findBox(pick, { label = "Ask about any company", placeholder = "Ask about any company…" } = {}) {
  boxes += 1;
  const id = `found-${boxes}`;
  let found = [];
  let active = -1;
  let turn = 0;
  let timer;
  const list = h("ul", { id, role: "listbox", hidden: true, "aria-label": "Companies found" });
  const input = h("input", { type: "search", placeholder, autocomplete: "off", spellcheck: "false", role: "combobox",
    "aria-label": label, "aria-expanded": "false", "aria-controls": id, "aria-autocomplete": "list" });

  function show() {
    const open = found.length > 0 || (input.value.trim().length > 1 && list.dataset.empty === "yes");
    list.hidden = !open;
    input.setAttribute("aria-expanded", String(open));
    list.replaceChildren(...(found.length
      ? found.map((stock, i) => h("li", { id: `${id}-${i}`, role: "option", "aria-selected": String(i === active),
        onpointerdown: (event) => { event.preventDefault(); choose(i); } },
        h("div", {}, h("b", {}, stock.name), " ", h("span", {}, stock.symbol)), stock.verdict ? word(stock.verdict) : h("span", {}, "not checked yet")))
      : [h("li", { role: "option", "aria-disabled": "true" }, h("span", {}, "No NSE company matches that."))]));
    if (active >= 0) input.setAttribute("aria-activedescendant", `${id}-${active}`);
    else input.removeAttribute("aria-activedescendant");
  }
  function close() { found = []; active = -1; delete list.dataset.empty; show(); }
  function choose(i) {
    const stock = found[i];
    if (!stock) return;
    close();
    input.value = "";
    pick(stock);
  }
  async function look() {
    const mine = ++turn;
    const text = input.value.trim();
    if (!text) { close(); return; }
    try {
      const { results } = await get("search", { q: text });
      if (mine !== turn) return;
      found = results;
      active = results.length ? 0 : -1;
      list.dataset.empty = results.length ? "no" : "yes";
    } catch { found = []; }
    if (mine === turn) show();
  }
  input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(look, 120); });
  input.addEventListener("blur", () => { turn += 1; close(); });
  input.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      if (!found.length) return;
      event.preventDefault();
      active = (active + (event.key === "ArrowDown" ? 1 : -1) + found.length) % found.length;
      show();
    } else if (event.key === "Enter") {
      event.preventDefault();
      choose(active);
    } else if (event.key === "Escape" && !list.hidden) {
      event.preventDefault();
      event.stopPropagation();
      close();
    }
  });
  return h("div", { class: "find" }, input, list);
}

// ── sheets and messages ───────────────────────────────────────────────────
const dialog = () => document.getElementById("sheet");

export function openSheet(title, ...content) {
  const box = dialog();
  box.replaceChildren(
    h("button", { class: "close", type: "button", "aria-label": "Close", onclick: closeSheet }, "×"),
    h("h2", { id: "sheet-title" }, title), ...content.flat().filter(Boolean));
  if (!box.open) box.showModal();
  box.scrollTop = 0;
  box.querySelector("input:not([type=hidden]), select")?.focus();
}
export const closeSheet = () => dialog().close();

let fading;
export function toast(...content) {
  const box = document.getElementById("toast");
  box.replaceChildren(...content);
  box.classList.add("on");
  clearTimeout(fading);
  fading = setTimeout(() => box.classList.remove("on"), 5200);
}

export function field(label, control, hint) {
  return h("label", { class: "field" }, h("span", {}, label), control, hint && h("small", {}, hint));
}

export function head(title, text, ...side) {
  return h("div", { class: "head" }, h("div", {}, h("h1", {}, title), text && h("p", {}, text)), side);
}

export const versus = (mine, index) => (mine == null || index == null ? null : mine - index);
export const gainText = (rs, pct) => `${rupees(Math.abs(rs ?? NaN))} ${rs >= 0 ? "up" : "down"} (${percent(pct, { sign: true })})`;
