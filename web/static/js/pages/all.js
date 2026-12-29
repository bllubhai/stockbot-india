// All stocks: every company StockBot judged, to sort and filter.

import { h, number, percent, plural, rupees } from "../dom.js";
import { get } from "../api.js";
import { stockLink, word } from "../parts.js";

const COLUMNS = [
  ["name", "Company", "text"], ["verdict", "Answer", "text"], ["rank", "Rank", "num"], ["company", "Company health", "num"], ["price_rank", "Price", "num"],
  ["trend", "Trend", "num"], ["price", "Share price", "num"], ["ret_12m", "1 year", "num"], ["pe", "Price ÷ profit", "num"], ["market_cap_cr", "Worth, ₹ cr", "num"],
];
const PAGE = 100;

export async function all({ go }) {
  const { columns, rows } = await get("all");
  const stocks = rows.map((row) => Object.fromEntries(row.map((value, i) => [columns[i], value])));
  let sort = "rank";
  let down = true;
  let limit = PAGE;
  const text = h("input", { type: "search", placeholder: "Name or symbol…", "aria-label": "Name or symbol", oninput: () => { limit = PAGE; draw(); } });
  const pick = (label, options) => h("select", { "aria-label": label, onchange: () => { limit = PAGE; draw(); } }, options.map(([value, name]) => h("option", { value }, name)));
  const answer = pick("Answer", [["", "BUY and DON'T BUY"], ["BUY", "Only BUY"], ["DON'T BUY", "Only DON'T BUY"]]);
  const size = pick("Size", [["", "Any size"], ["Big", "Big"], ["Medium", "Medium"], ["Small", "Small"], ["Tiny", "Tiny"]]);
  const sector = pick("Kind of business", [["", "Every kind of business"], ...[...new Set(stocks.map((x) => x.sector).filter(Boolean))].sort().map((x) => [x, x])]);
  const count = h("p", { class: "quiet", "aria-live": "polite" });
  const more = h("button", { class: "btn", type: "button", onclick: () => { limit += PAGE; draw(); } }, "Show more");
  const headRow = h("tr", {});
  const body = h("tbody", {});

  function draw() {
    const want = text.value.trim().toLowerCase();
    const found = stocks.filter((x) => (!want || x.name.toLowerCase().includes(want) || x.symbol.toLowerCase().includes(want))
      && (!answer.value || x.verdict === answer.value) && (!size.value || x.size === size.value) && (!sector.value || x.sector === sector.value));
    // Unknown values always go last, whichever way the table is sorted.
    found.sort((a, b) => {
      const [p, q] = [a[sort], b[sort]];
      if (p == null || q == null) return (p == null) - (q == null);
      return (typeof p === "string" ? p.localeCompare(q) : p - q) * (down ? -1 : 1);
    });
    headRow.replaceChildren(...COLUMNS.map(([key, name, kind]) => h("th", { scope: "col", class: kind === "num" ? "num" : "", "aria-sort": key === sort && (down ? "descending" : "ascending") },
      h("button", { type: "button", onclick: () => { if (key === sort) down = !down; else { sort = key; down = kind === "num"; } draw(); } }, name, key === sort && (down ? " ↓" : " ↑")))));
    const rank = (v) => h("td", { class: "num" }, v == null ? "–" : Math.floor(v));
    body.replaceChildren(...found.slice(0, limit).map((x) => h("tr", { "data-size": x.size, onclick: () => go(stockLink(x.symbol)) },
      h("td", {}, h("a", { href: stockLink(x.symbol) }, h("b", {}, x.name)), h("span", {}, x.symbol)), h("td", {}, word(x.verdict)),
      rank(x.rank), rank(x.company), rank(x.price_rank), rank(x.trend), h("td", { class: "num" }, rupees(x.price)),
      h("td", { class: "num" }, percent(x.ret_12m, { sign: true, digits: 0 })), h("td", { class: "num" }, number(x.pe)), h("td", { class: "num" }, number(x.market_cap_cr, 0)))));
    count.textContent = found.length ? plural(found.length, "stock") : "No stock matches. Try fewer filters.";
    more.hidden = found.length <= limit;
  }
  draw();
  return { page: h("div", {}, h("div", { class: "head" }, h("div", {}, h("h1", {}, "Every stock StockBot checked"),
    h("p", {}, "Ranks go from 0 to 100. A rank of 80 means better than 80% of the others."))),
    h("div", { class: "filters-row" }, text, answer, size, sector, count),
    h("div", { class: "scroll" }, h("table", { class: "sorts" }, h("thead", {}, headRow), body)), h("p", { class: "actions" }, more)) };
}
