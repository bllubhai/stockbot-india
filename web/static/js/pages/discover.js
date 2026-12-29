// Discover: one certificate at a time, best first, each with a final answer.

import { h, plural } from "../dom.js";
import { get } from "../api.js";
import { state } from "../state.js";
import { certificate, findBox, head, slip, stockLink } from "../parts.js";
import { openBuy, saveButton } from "../trade.js";
import { startUpdate } from "../update.js";

const SIZES = ["Big", "Medium", "Small", "Tiny"];
const remembered = (key, fallback) => sessionStorage.getItem(key) ?? fallback;

export async function discover({ go }) {
  const search = findBox((stock) => go(stockLink(stock.symbol)));
  if (!state.home?.scan) return firstRun(search);
  const { picks, almost, problems } = await get("discover");

  let size = remembered("size", "All");
  let sector = remembered("sector", "All");
  let shown = [];
  let at = 0;

  const title = h("h1", {});
  const deck = h("div", { class: "deck" });
  const sectors = [...new Set(picks.map((p) => p.sector).filter(Boolean))].sort();
  const kinds = h("select", { "aria-label": "Kind of business", onchange: () => { sector = kinds.value; filter(); } },
    h("option", { value: "All" }, "Every kind of business"), sectors.map((name) => h("option", { value: name, selected: name === sector }, name)));
  const chips = ["All", ...SIZES].map((name) => {
    const n = name === "All" ? picks.length : picks.filter((p) => p.size === name).length;
    return h("button", { class: "chip", type: "button", disabled: n === 0, onclick: () => { size = name; filter(); } }, `${name === "All" ? "Any size" : name} ${n}`);
  });

  function filter() {
    if (!sectors.includes(sector)) sector = "All";
    sessionStorage.setItem("size", size);
    sessionStorage.setItem("sector", sector);
    kinds.value = sector;
    ["All", ...SIZES].forEach((name, i) => chips[i].setAttribute("aria-pressed", String(name === size)));
    const last = remembered("seen", "");
    shown = picks.filter((p) => (size === "All" || p.size === size) && (sector === "All" || p.sector === sector));
    at = Math.max(0, shown.findIndex((p) => p.symbol === last));
    title.textContent = shown.length
      ? `${plural(shown.length, "stock passes", "stocks pass")} ${size === "All" && sector === "All" ? "today" : "this filter"}. Best one first.`
      : "Nothing passes this filter today.";
    draw();
  }

  function draw() {
    const stock = shown[at];
    if (!stock) {
      deck.replaceChildren(h("div", { class: "empty" }, h("p", {}, picks.length
        ? "Try any size and every kind of business."
        : "No stock passes every check today. That happens, and waiting costs nothing. Below are the ones that came closest.")));
      return;
    }
    sessionStorage.setItem("seen", stock.symbol);
    const move = (to) => { at = (to + shown.length) % shown.length; draw(); };
    const next = Array.from({ length: Math.min(5, shown.length - 1) }, (_, k) => (at + 1 + k) % shown.length);
    deck.replaceChildren(
      certificate(stock, { fresh: true, actions: [
        h("button", { class: "btn main", type: "button", onclick: () => openBuy(stock) }, stock.owned ? "Buy more" : "Buy"),
        saveButton(stock),
        h("a", { class: "btn plain", href: stockLink(stock.symbol) }, "Tell me more"),
        shown.length > 1 && h("button", { class: "btn plain last", type: "button", onclick: () => move(at + 1) }, "Next stock →"),
      ] }),
      h("aside", { class: "queue" },
        next.length > 0 && [h("h3", {}, "Next up", h("span", {}, "rank out of 100")), next.map((i) => slip(shown[i], { act: () => move(i), right: Math.floor(shown[i].rank) }))],
        h("p", { class: "trial" }, state.home.trial, " ", h("a", { href: "#/scoreboard" }, "See the record"))));
    keys = { b: () => openBuy(stock), ArrowRight: () => move(at + 1), n: () => move(at + 1), ArrowLeft: () => move(at - 1) };
  }

  let keys = {};
  const page = h("div", {}, h("div", { class: "head" }, title, search),
    picks.length > 0 && h("div", { class: "filters-row" }, h("div", { class: "chips", role: "group", "aria-label": "Company size" }, chips), sectors.length > 1 && kinds),
    deck,
    almost.length > 0 && h("section", { class: "section" }, h("h2", {}, "Nearly made it"),
      h("p", { class: "quiet" }, "These pass every check, but other stocks rank higher. DON'T BUY for now."),
      h("div", { class: "pair" }, almost.map((stock) => slip(stock, { right: Math.floor(stock.rank) })))));
  filter();
  return { page, problems, keys: (key) => keys[key] };
}

function firstRun(search) {
  const start = h("button", { class: "btn main", type: "button", onclick: () => startUpdate(start) }, "Check the market now");
  return { page: h("div", {}, h("div", { class: "head" }, h("h1", {}, "StockBot hasn't checked the market yet."), search),
    h("div", { class: "empty" }, h("p", {}, "The first check reads the prices and accounts of every company on NSE. It takes about 25 minutes. After that, updates take a minute or two."), start)) };
}
