// Scoreboard: has the rule earned any trust yet? Losses are shown like wins.

import { day, h, percent, plural, roughly, signedRupees, tone } from "../dom.js";
import { get } from "../api.js";
import { head } from "../parts.js";

const STATUS = { "on trial": "On trial", working: "Working", "not working": "Not working", "practice run": "Practice run" };
const TITLES = { buy: "When it says BUY", careful: "When it says be careful" };
const AGAINST = [["gap_average", "average stock", "var(--chart-1)"], ["gap_fund", "index fund", "var(--chart-2)"]];

export async function scoreboard() {
  const { rules: board, replay, mine, problems } = await get("scoreboard", null, { timeout: 120000 });
  const page = h("div", {},
    head(STATUS[board.buy.status] === "Working" ? "The BUY rule is working so far." : STATUS[board.buy.status] === "Not working" ? "The BUY rule is not working." : "The BUY rule is still on trial.",
      `StockBot saves every answer before the result is known, then checks it against the average stock and a real index fund. The rule was written on ${day(board.frozen_on)} and has not changed since.`),
    h("div", { class: "split" }, record("buy", board.buy), record("careful", board.careful)),
    mine && own(mine),
    replay && practice(replay),
    h("section", { class: "section" }, h("h2", {}, "How the score is kept"), h("ul", { class: "points dot" }, (board.how ?? []).map((text) => h("li", {}, text)))));
  return { page, problems };
}

function record(rule, r) {
  const done = r.periods ?? 0;
  return h("section", { class: "panel" }, h("h2", {}, TITLES[rule]),
    h("p", { class: "quiet", style: { margin: "4px 0 14px" } }, `${STATUS[r.status] ?? r.status}: ${done} of ${r.periods_needed} separate 2-month periods finished`),
    h("div", { class: "meter", style: { "--note": "var(--gold)" } }, h("i", { style: { width: `${Math.min(100, (100 * done) / r.periods_needed)}%` } })),
    h("ul", { class: "points dot", style: { "margin-top": "14px" } }, (r.text ?? []).map((text) => h("li", {}, text))),
    gaps(r), checks(r));
}

/** How far ahead or behind, for each waiting time. One scale for every bar. */
function gaps(r) {
  const waits = (r.horizons ?? []).filter((w) => w.finished > 0);
  if (!waits.length) return null;
  const most = Math.max(1, ...waits.flatMap((w) => AGAINST.map(([key]) => Math.abs(w[key] ?? 0))));
  const bar = (value, color) => {
    if (value == null) return h("div", { class: "gap-bar" }, h("b", { class: "quiet", style: { left: "calc(50% + 10px)" } }, "not known"));
    const width = (Math.abs(value) / most) * 34;
    const ahead = value >= 0;
    return h("div", { class: "gap-bar" },
      h("i", { style: { "--c": color, width: `${width}%`, [ahead ? "left" : "right"]: "50%", "border-radius": ahead ? "0 4px 4px 0" : "4px 0 0 4px" } }),
      h("b", { style: { [ahead ? "left" : "right"]: `calc(50% + ${width}% + 8px)` } }, `${value > 0 ? "+" : value < 0 ? "−" : ""}${Math.abs(value).toFixed(1)}`));
  };
  return h("figure", { class: "chart", style: { "margin-top": "20px" } },
    h("figcaption", { style: { margin: "0 0 12px" } }, h("div", { class: "legend" }, AGAINST.map(([, name, color]) => h("span", {}, h("i", { style: { "--c": color, height: "10px", width: "10px" } }), `Against the ${name}`)))),
    h("div", { class: "versus" }, waits.map((w) => h("div", {}, h("h3", {}, `After ${w.sessions} trading days`),
      AGAINST.map(([key, name, color]) => h("div", { "aria-label": `Against the ${name}: ${w[key] == null ? "not known" : `${w[key].toFixed(1)} points`}`, role: "img" }, bar(w[key], color)))))),
    h("p", { class: "quiet small", style: { "margin-top": "10px" } }, "Points gained or lost on every ₹100, after costs."));
}

function checks(r) {
  if (!r.checks?.length) return null;
  const n = (value) => h("td", { class: `num ${tone(value)}` }, percent(value, { sign: true }));
  return h("details", { style: { "margin-top": "16px" } }, h("summary", {}, `Every result, ${plural(r.checks.length, "date")}`), h("div", { class: "scroll" }, h("table", {},
    h("thead", {}, h("tr", {}, ["Bought", "Checked", "Stocks", "They did", "Average stock", "Index fund"].map((name, i) => h("th", { scope: "col", class: i > 1 ? "num" : "" }, name)))),
    h("tbody", {}, r.checks.map((c) => h("tr", {}, h("td", {}, day(c.bought_on)), h("td", {}, day(c.checked_on)), h("td", { class: "num" }, c.picks), n(c.result_pct), n(c.average_pct), n(c.fund_pct)))))));
}

function practice(replay) {
  return h("section", { class: "section" }, h("h2", {}, "Practice run on the old scans"),
    h("ul", { class: "points dot", style: { "max-width": "80ch" } }, (replay.text ?? []).map((text) => h("li", {}, text))),
    replay.ready && h("div", { class: "split", style: { "margin-top": "20px" } },
      ["buy", "careful"].map((rule) => h("div", { class: "panel" }, h("h3", {}, TITLES[rule]), gaps(replay[rule]), checks(replay[rule])))),
    replay.differences?.length > 0 && h("details", { style: { "margin-top": "16px" } }, h("summary", {}, "What the practice run cannot do"), h("ul", { class: "points dot" }, replay.differences.map((text) => h("li", {}, text)))));
}

function own(mine) {
  if (!mine.invested) return null;
  return h("section", { class: "section" }, h("h2", {}, "Your own stocks"), h("dl", { class: "sums" },
    h("div", {}, h("dt", {}, "You put in"), h("dd", {}, roughly(mine.invested))),
    h("div", {}, h("dt", {}, "Your result so far"), h("dd", { class: tone(mine.gain) }, signedRupees(mine.gain))),
    h("div", {}, h("dt", {}, "Against an index fund"), h("dd", { class: tone(mine.vs_index) }, signedRupees(mine.vs_index)))));
}
