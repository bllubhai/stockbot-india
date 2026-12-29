// New on NSE: companies that joined the exchange, added to the list by themselves.

import { day, h, percent, plural, rupees, tone } from "../dom.js";
import { get } from "../api.js";
import { stockLink, word } from "../parts.js";

const ago = (days) => (days <= 0 ? "today" : days === 1 ? "yesterday" : `${days} days ago`);

export async function fresh({ go }) {
  const data = await get("new");
  const list = data.listings ?? [];
  const month = list.filter((stock) => stock.days_listed <= 31).length;
  const page = h("div", {}, h("div", { class: "head" }, h("div", {},
    h("h1", {}, month ? `${plural(month, "company", "companies")} joined NSE in the last month.` : "No company joined NSE in the last month."),
    h("p", {}, "StockBot adds every new company to its list by itself and follows it from day one. It needs about 6 months of prices before it can say BUY."))),
    data.stale && h("div", { class: "banner" }, data.note ?? `NSE could not be reached, so this list is from ${day(data.checked_at)}.`));
  if (list.length) {
    page.append(h("div", { class: "scroll" }, h("table", { class: "sorts" },
      h("thead", {}, h("tr", {}, h("th", { scope: "col" }, "Company"), h("th", { scope: "col" }, "Joined"), h("th", { scope: "col", class: "num" }, "First day"), h("th", { scope: "col", class: "num" }, "Now"),
        h("th", { scope: "col", class: "num" }, "Since then"), h("th", { scope: "col" }, "Answer"))),
      h("tbody", {}, list.map((stock) => h("tr", { "data-size": stock.size, onclick: () => go(stockLink(stock.symbol)) },
        h("td", {}, h("a", { href: stockLink(stock.symbol) }, h("b", {}, stock.name)), h("span", {}, stock.symbol)),
        h("td", {}, day(stock.listed_on), h("span", {}, ago(stock.days_listed))),
        h("td", { class: "num" }, rupees(stock.first_price)), h("td", { class: "num" }, rupees(stock.price)),
        h("td", { class: `num ${tone(stock.change_pct)}` }, percent(stock.change_pct, { sign: true })),
        h("td", {}, stock.code === "TOO_NEW" && stock.judged_from ? h("span", { class: "small" }, `Too new. Ready around ${day(stock.judged_from)}`) : stock.verdict ? word(stock.verdict) : "Not checked yet")))))));
  }
  const names = (data.renamed ?? []).map(([before, now]) => `${before} is now ${now}`);
  const gone = (data.removed ?? []).map((item) => (typeof item === "string" ? item : item.name ?? item.symbol));
  if (names.length) page.append(h("section", { class: "section" }, h("h2", {}, "Changed their symbol"), h("p", { class: "quiet" }, `${names.join(", ")}. Their history came along.`)));
  if (gone.length) page.append(h("section", { class: "section" }, h("h2", {}, "Left the list"), h("p", { class: "quiet" }, `${gone.join(", ")}.`)));
  return { page, problems: data.problems };
}
