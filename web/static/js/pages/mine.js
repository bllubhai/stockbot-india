// My stocks: what the owner bought, what it is worth, and KEEP, WATCH or SELL.

import { clock, day, h, heldFor, number, percent, plural, roughly, rupees, signedRupees, tone } from "../dom.js";
import { get } from "../api.js";
import { rosette } from "../engrave.js";
import { points, slip, stamp, stockLink } from "../parts.js";
import { openBuy, openFix, openSell } from "../trade.js";
import { state } from "../state.js";

const ORDER = { SELL: 0, WATCH: 1, KEEP: 2 };

export async function mine() {
  const data = await get("mine", null, { timeout: 60000 });
  const positions = [...data.positions].sort((a, b) => (ORDER[a.answer?.answer] ?? 3) - (ORDER[b.answer?.answer] ?? 3) || b.value - a.value);
  const add = h("button", { class: "btn", type: "button", onclick: () => openBuy() }, "Add a stock you own");

  const page = h("div", {}, data.notice && h("div", { class: "banner", role: "status" }, h("p", {}, data.notice)));
  if (!positions.length) {
    page.append(h("div", { class: "head" }, h("h1", {}, "You haven't added any stocks yet.")),
      h("div", { class: "empty" }, h("p", {}, "Press Buy on a stock in Discover, or add one you already own. StockBot will follow its price and tell you if it's time to sell."),
        h("div", { class: "actions" }, h("a", { class: "btn main", href: "#/discover" }, "Go to Discover"), add)));
  } else {
    page.append(h("div", { class: "head" }, h("div", {}, h("h1", {}, data.week?.todo ?? "Your stocks"), priceNote(data)), add),
      sums(data.totals), h("div", {}, positions.map(stub)));
  }
  if (data.week?.dates?.length) page.append(section("Coming up for your stocks", h("ul", { class: "timeline" }, data.week.dates.map((d) =>
    h("li", {}, h("time", { datetime: d.date }, day(d.date, { year: false })), h("span", {}, h("b", {}, d.name ?? d.symbol), `: ${d.text}`))))));
  if (data.saved?.length) page.append(section("Saved for later", h("div", { class: "pair" }, data.saved.map((stock) => slip(stock, { under: stock.verdict === "BUY" ? "BUY today" : stock.headline })))));
  if (data.sales?.length) page.append(section("What you sold", sold(data.sales)));

  return { page, problems: data.problems, every: state.home?.market?.open ? 60 : null };
}

const section = (title, ...content) => h("section", { class: "section" }, h("h2", {}, title), content);

function priceNote({ live_at: at, live_source: source }) {
  if (!at) return null;
  return h("p", {}, source === "live" ? `Live prices from ${clock(at)}.` : `Closing prices of ${day(at)}.`);
}

function sums(t) {
  const against = t.vs_index;
  const box = (name, value, under, look) => h("div", {}, h("dt", {}, name), h("dd", { class: look }, value, under && h("small", {}, under)));
  return h("dl", { class: "sums" },
    box("Worth now", roughly(t.value), `You paid ${roughly(t.invested)}`),
    box(t.gain < 0 ? "Down" : "Up", roughly(Math.abs(t.gain)), percent(t.gain_pct, { sign: true }), tone(t.gain)),
    t.today != null && box("Today", signedRupees(t.today), null, tone(t.today)),
    against != null && box("Against an index fund", signedRupees(against), against < 0 ? "The fund would have done better" : "You did better than the fund", tone(against)));
}

function stub(position) {
  const answer = position.answer ?? {};
  const says = answer.answer ?? "KEEP";
  return h("article", { class: "stub", "data-size": position.size, "aria-label": `${position.name}: ${says}` },
    rosette(position.symbol, { fine: false }),
    h("div", {}, h("h3", {}, h("a", { href: stockLink(position.symbol) }, position.name)),
      h("p", { class: "quiet" }, `${plural(position.qty, "share")} at ${rupees(position.avg_price)}, ${heldFor(position.days_held)}`)),
    h("div", { class: "worth" }, h("b", {}, roughly(position.value)),
      h("p", { class: tone(position.gain) }, `${signedRupees(position.gain)} (${percent(position.gain_pct, { sign: true })})`,
        position.yearly_pct != null && h("span", { class: "quiet small" }, ` ${percent(position.yearly_pct, { sign: true })} a year`)),
      h("p", { class: "quiet small" }, position.price == null ? "No price found" : `Now ${rupees(position.price)}${position.price_is_old ? `, price of ${day(position.price_date, { year: false })}` : ""}`)),
    stamp(says),
    h("div", { class: "says" }, h("p", {}, answer.headline),
      says !== "KEEP" && points(answer.why, "minus"),
      answer.tax?.note && h("p", { class: "quiet small" }, answer.tax.note),
      h("div", { class: "row" },
        h("button", { class: `btn slim ${says === "SELL" ? "main" : ""}`, type: "button", onclick: () => openSell(position) }, "I sold it"),
        h("button", { class: "btn slim", type: "button", onclick: () => openBuy(position) }, "Buy more"),
        h("button", { class: "btn slim plain", type: "button", onclick: () => openFix(position) }, "Fix a mistake")),
      h("details", { style: { "margin-top": "12px" } }, h("summary", {}, says === "SELL" ? "More about this" : "When StockBot would say SELL"),
        says === "KEEP" && answer.why?.length > 0 && [h("h4", {}, "Why keep it"), points(answer.why, "plus")],
        answer.sell_if?.length > 0 && [says !== "SELL" && h("h4", {}, "It becomes SELL if one of these happens"), points(answer.sell_if, "dot")],
        position.index_value != null && h("p", { class: "quiet small", style: { "margin-top": "8px" } },
          `The same money in an index fund would be ${roughly(position.index_value)} now.`),
        answer.checked_on && h("p", { class: "quiet small" }, `Company last checked on ${day(answer.checked_on)}.`))));
}

function sold(sales) {
  return h("div", { class: "scroll" }, h("table", {},
    h("thead", {}, h("tr", {}, ["Stock", "Shares", "Bought", "Sold", "You made", "Index fund did"].map((name, i) => h("th", { scope: "col", class: i ? "num" : "" }, name)))),
    h("tbody", {}, sales.map((sale) => h("tr", {}, h("th", { scope: "row" }, sale.name ?? sale.symbol), h("td", { class: "num" }, number(sale.qty, 0)),
      h("td", { class: "num" }, `${rupees(sale.buy_price)}, ${day(sale.bought_on)}`), h("td", { class: "num" }, `${rupees(sale.price)}, ${day(sale.on)}`),
      h("td", { class: `num ${tone(sale.gain)}` }, `${signedRupees(sale.gain)} (${percent(sale.gain_pct, { sign: true })})`),
      h("td", { class: "num" }, percent(sale.index_pct, { sign: true })))))));
}
