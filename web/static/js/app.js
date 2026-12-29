// The page's conductor: which screen is open, the counts in the top bar, the keys.

import { h } from "./dom.js";
import { state, loadHome, on } from "./state.js";
import { follow, showFresh } from "./update.js";
import { discover } from "./pages/discover.js";
import { stock } from "./pages/stock.js";
import { mine } from "./pages/mine.js";
import { fresh } from "./pages/fresh.js";
import { scoreboard } from "./pages/scoreboard.js";
import { plan } from "./pages/plan.js";
import { all } from "./pages/all.js";

const PAGES = {
  discover: [discover, "Discover"],
  stock: [stock, "Stock"],
  mine: [mine, "My stocks"],
  new: [fresh, "New on NSE"],
  scoreboard: [scoreboard, "Scoreboard"],
  plan: [plan, "Money plan"],
  all: [all, "All stocks"],
};

const root = document.getElementById("page");
const sheet = document.getElementById("sheet");
let turn = 0;
let keys = null;
let timer = null;

const go = (hash) => { location.hash = hash; };
const place = () => {
  const [name, ...rest] = location.hash.replace(/^#\/?/, "").split("/");
  return { name: PAGES[name] ? name : "discover", symbol: decodeURIComponent(rest.join("/") || "") };
};

/** Draw the current screen. `quiet` keeps the reader's place: used when data changed. */
async function show({ quiet = false } = {}) {
  const mineTurn = ++turn;
  const { name, symbol } = place();
  const [render, title] = PAGES[name];
  clearTimeout(timer);
  for (const link of document.querySelectorAll(".top nav a")) {
    if (link.getAttribute("href") === `#/${name}`) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (!quiet) {
    keys = null;
    root.replaceChildren(h("p", { class: "loading" }, "One moment…"));
    window.scrollTo(0, 0);
  }
  let result;
  try {
    if (!state.home) await loadHome();
    result = await render({ go, symbol });
  } catch (error) {
    console.error(error);
    result = { page: problem(error) };
  }
  if (mineTurn !== turn) return;
  document.title = `${result.title ?? title} · StockBot`;
  root.replaceChildren(banner() ?? "", missing(result.problems) ?? "", result.page);
  keys = result.keys ?? null;
  if (!quiet) root.focus({ preventScroll: true });
  if (result.every) timer = setTimeout(() => { if (!document.hidden && !sheet.open) show({ quiet: true }); else timer = setTimeout(() => show({ quiet: true }), 60000); }, result.every * 1000);
}

function problem(error) {
  return h("div", { class: "empty" }, h("h1", {}, "This page didn't load"), h("p", {}, error.message),
    h("button", { class: "btn main", type: "button", onclick: () => show() }, "Try again"));
}

/** One warning at the top when the numbers on the page deserve less trust. */
function banner() {
  const { scan } = state.home ?? {};
  if (!scan) return null;
  const text = !scan.complete
    ? scan.note ?? "The last update did not reach every company. Update again to fill the gaps."
    : scan.sessions_old > 3 ? `These answers are ${scan.sessions_old} trading days old. Get new prices before you decide anything.` : null;
  return text && h("div", { class: "banner", role: "status" }, h("p", {}, text));
}

/** What could not be loaded for this page. The rest of it is still right. */
function missing(problems) {
  const all = [...new Set([...(state.home?.problems ?? []), ...(problems ?? [])])];
  return all.length ? h("p", { class: "quiet small", role: "status", style: { "margin-bottom": "14px" } }, all.join(" ")) : null;
}

function counts({ counts: n = {} }) {
  const set = (key, value, alert) => {
    const el = document.querySelector(`[data-count="${key}"]`);
    el.hidden = !value;
    el.textContent = value || "";
    el.classList.toggle("alert", Boolean(alert));
  };
  set("mine", n.needs_look || n.mine, n.needs_look > 0);
  set("new", n.new);
}

on("home", (home) => { counts(home); showFresh(); if (home.update?.running) follow(); });
on("changed", () => show({ quiet: true }));
addEventListener("hashchange", () => { if (sheet.open) sheet.close(); show(); });
addEventListener("keydown", (event) => {
  if (sheet.open || event.metaKey || event.ctrlKey || event.altKey || /^(INPUT|SELECT|TEXTAREA)$/.test(event.target.tagName) || event.target.closest?.(".chart-plot")) return;
  const act = keys?.(event.key.length === 1 ? event.key.toLowerCase() : event.key);
  if (act) { event.preventDefault(); act(); }
});
sheet.addEventListener("click", (event) => { if (event.target === sheet) sheet.close(); });
document.addEventListener("visibilitychange", () => { if (!document.hidden && state.home) loadHome().catch(() => {}); });

show();
