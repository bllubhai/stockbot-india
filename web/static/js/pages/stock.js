// Everything StockBot knows about one company, with the answer on top.

import { crore, day, h, number, percent, plural, rupees } from "../dom.js";
import { get, post } from "../api.js";
import { lineChart } from "../chart.js";
import { certificate, findBox, points, stockLink, toast } from "../parts.js";
import { openBuy, openFix, openSell, saveButton } from "../trade.js";
import { tell } from "../state.js";

const CHECKS = {
  Fundamentals: "Growth and profit", "Financial Health": "Debt and safety", Valuation: "What you pay", Competitive: "Size and strength",
  Macro: "Kind of business", "Sentiment/Tech": "Mood of the price", "Future Potential": "What experts expect",
};
const share = (v, digits = 1) => (v == null ? "–" : percent(v * 100, { digits }));

export async function stock({ go, symbol }) {
  const data = await get("stock", { symbol });
  const it = data.stock;
  it.saved = data.saved;
  const mine = data.mine;

  const again = h("button", { class: "btn plain last", type: "button", onclick: async () => {
    again.disabled = true;
    again.textContent = "Checking…";
    try {
      await post("check", { symbol: it.symbol }, { timeout: 90000 });
      tell("changed");
      toast(`${it.name} was checked again just now.`);
    } catch (error) {
      toast(error.message);
      again.disabled = false;
      again.textContent = "Check it again now";
    }
  } }, it.code === "NOT_CHECKED" ? "Check it now" : "Check it again now");

  const page = h("div", {},
    h("div", { class: "head" }, h("a", { class: "quiet", href: "#/discover" }, "← Discover"), findBox((found) => go(stockLink(found.symbol)))),
    mine && owned(mine),
    certificate(it, { page: true, actions: [
      h("button", { class: "btn main", type: "button", onclick: () => openBuy(it) }, mine ? "Buy more" : "Buy"), saveButton(it), again] }),
    it.verdict !== "BUY" && it.risks?.length > 0 && section("Watch out", null, points(it.risks, "minus")),
    price(data, it),
    parts(it),
    accounts(it),
    figures(it),
    seven(it, data.chart_read),
    data.dates?.length > 0 && section("Coming up", null, h("ul", { class: "timeline" }, data.dates.map((d) => h("li", {}, h("time", { datetime: d.date }, day(d.date, { year: false })), h("span", {}, d.text))))),
    news(it));
  return { page, problems: data.problems, title: it.name, keys: (key) => ({ b: () => openBuy(it) })[key] };
}

const section = (title, text, ...content) => h("section", { class: "section" }, h("h2", {}, title), text && h("p", { class: "quiet" }, text), content);

function owned(position) {
  const answer = position.answer ?? {};
  return h("div", { class: "banner" },
    h("div", {}, h("b", {}, `You own ${plural(position.qty, "share")}: `), `${answer.answer ?? ""}. ${answer.headline ?? ""}`),
    h("div", { class: "chips" },
      h("button", { class: "btn slim", type: "button", onclick: () => openSell(position) }, "I sold it"),
      h("button", { class: "btn slim plain", type: "button", onclick: () => openFix(position) }, "Fix a mistake")));
}

function price({ chart, mine }, it) {
  if (!chart?.dates?.length || chart.dates.length < 2) return section("Share price", "There are too few trading days to draw a chart yet.");
  const marks = (mine?.lots ?? []).filter((lot) => lot.on >= chart.dates[0]).slice(0, 4)
    .map((lot) => ({ date: lot.on, value: lot.price_now_terms ?? lot.price, text: "You bought" }));
  const span = [it.low_52w, it.high_52w].every((v) => v != null) && `Over the last year it moved between ${rupees(it.low_52w)} and ${rupees(it.high_52w)}.`;
  return section("Share price", span || null, h("div", { class: "panel" }, lineChart({
    dates: chart.dates, marks, format: (v, axis) => rupees(axis ? Math.round(v) : v).replace(/\.00$/, ""),
    series: [
      { name: "Share price", short: "Price", values: chart.close, color: "var(--chart-1)" },
      { name: "Average of the last 200 trading days", short: "200-day avg", values: chart.avg200, color: "var(--chart-2)" },
    ],
    label: `Share price of ${it.name} from ${day(chart.dates[0])} to ${day(chart.dates.at(-1))}`,
  })));
}

function parts(it) {
  const rows = [["company", "The company"], ["price", "The price"], ["trend", "The trend"]].map(([key, title]) => {
    const part = it.pillars?.[key];
    if (!part || (!part.good?.length && !part.bad?.length)) return null;
    return h("div", {}, h("h3", {}, `${title}: ${(part.label ?? "not known").toLowerCase()}`), points(part.good, "plus"), points(part.bad, "minus"));
  }).filter(Boolean);
  return rows.length ? section("What the answer is based on", null, h("div", { class: "trio" }, rows)) : null;
}

function accounts(it) {
  const years = (it.years ?? []).slice(-5);
  if (!years.length) return null;
  const row = (title, key) => (years.some((y) => y[key] != null)
    ? h("tr", {}, h("th", { scope: "row" }, title), years.map((y) => h("td", { class: `num ${y[key] < 0 ? "down" : ""}` }, y[key] == null ? "–" : `${y[key] < 0 ? "−" : ""}${crore(Math.abs(y[key]) / 1e7)}`))) : null);
  return section("The last few years", "From the company's own yearly accounts.", h("div", { class: "scroll" }, h("table", {},
    h("thead", {}, h("tr", {}, h("th", {}, "Year ending"), years.map((y) => h("th", { class: "num", scope: "col" }, y.year)))),
    h("tbody", {}, row("Sales", "revenue"), row("Profit", "profit"), row("Cash the business made", "op_cash"), row("Cash left after investing", "fcf"), row("Debt", "debt")))));
}

function figures(it) {
  const f = it.fields ?? {};
  const list = [
    ["Company is worth", crore(it.market_cap_cr)],
    ["Price ÷ yearly profit per share", f.pe != null ? number(f.pe) : f.eps < 0 ? "Makes a loss" : "–"],
    ["Price ÷ book value", number(f.pb)],
    ["Yearly profit per ₹100 of owners' money", f.roe == null ? "–" : rupees(f.roe * 100, { exact: true })],
    ["Profit per ₹100 of sales", f.profit_margin == null ? "–" : rupees(f.profit_margin * 100, { exact: true })],
    ["Sales growth, latest quarter", share(f.revenue_growth)],
    ["Profit growth, latest quarter", share(f.earnings_growth)],
    ["Debt per ₹100 of owners' money", f.debt_equity == null ? "–" : rupees(f.debt_equity, { exact: true })],
    ["Dividend a year", share(f.dividend_yield, 2)],
    ["Price change in 1 year", percent(it.ret_12m, { sign: true })],
    ["Biggest fall in the last year", percent(it.worst_fall_1y)],
    ["Traded on a normal day", it.turnover_cr == null ? "–" : `₹${number(it.turnover_cr, it.turnover_cr < 10 ? 2 : 0)} cr`],
    ["Experts' average target", f.target_price ? `${rupees(f.target_price)} (${plural(f.analysts ?? 0, "expert")})` : "–"],
    ["Promoters' shares pledged", it.pledge?.pledged_pct == null ? "Not known" : percent(it.pledge.pledged_pct)],
    ["Bad loans", it.bank ? percent(it.bank.gross_bad_loans_pct, { digits: 2 }) : null],
    ["Listed on NSE since", day(it.listed_on)],
  ].filter(([, value]) => value != null);
  return section("Key numbers", it.facts_date && `Company facts read on ${day(it.facts_date)}.`,
    h("dl", { class: "facts" }, list.map(([name, value]) => h("div", {}, h("dt", {}, name), h("dd", {}, value)))));
}

function seven(it, chart) {
  const factors = Object.entries(it.factors ?? {});
  if (!factors.length) return null;
  return h("section", { class: "section" }, h("details", {}, h("summary", {}, h("b", {}, "All seven checks and the chart, in detail")),
    h("p", { class: "quiet small" }, "Only the marked ones decide the answer. The others are here to read."),
    h("div", { class: "scroll" }, h("table", {}, h("tbody", {}, factors.map(([name, f]) => h("tr", {},
      h("th", { scope: "row" }, CHECKS[name] ?? name, f.used && h("span", { class: "quiet small" }, " (decides)")),
      h("td", { class: "num" }, f.score == null ? "No data" : `${Math.round(f.score)} of 100`),
      h("td", {}, (f.reasons ?? []).map((r) => r.text).join(". "))))))),
    chart?.signals?.length > 0 && [h("h3", { style: { margin: "20px 0 6px" } }, "What the price chart shows"),
      points(chart.signals.map((signal) => signal.message), "dot")]));
}

function news(it) {
  const box = h("div", {}, h("p", { class: "quiet" }, "Looking for news…"));
  get("news", { symbol: it.symbol }, { timeout: 60000 }).then(({ news: items, filings, checked }) => {
    const story = (entry) => h("li", {}, entry.url ? h("a", { href: entry.url, target: "_blank", rel: "noopener noreferrer" }, entry.title) : entry.title,
      h("br"), h("span", {}, [entry.source, day(entry.date)].filter(Boolean).join(", ")));
    box.replaceChildren(
      items?.length ? h("ul", { class: "story" }, items.slice(0, 8).map(story)) : h("p", { class: "quiet" }, checked ? "No news about this company in the last 30 days." : "The news could not be loaded just now."),
      ...(filings?.length ? [h("h3", { style: { margin: "22px 0 4px" } }, "Told to the stock exchange"), h("ul", { class: "story" }, filings.slice(0, 6).map(story))] : []));
  }).catch(() => box.replaceChildren(h("p", { class: "quiet" }, "The news could not be loaded just now.")));
  return section("In the news", "News never changes the answer. It is here so you can read it yourself.", box);
}

