// The "Update" button and the thin progress bar under the top bar.

import { day, h, number } from "./dom.js";
import { get, post } from "./api.js";
import { state, changed } from "./state.js";
import { toast } from "./parts.js";

const bar = document.getElementById("updating");
const fresh = document.getElementById("fresh");
let watching = false;

const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const left = (seconds) => (seconds == null ? "" : seconds < 90 ? " Less than 2 minutes left." : ` About ${Math.round(seconds / 60)} minutes left.`);

export function showFresh() {
  const { scan, due } = state.home ?? {};
  if (!state.home) return;
  const button = h("button", { class: `btn slim ${due ? "main" : ""}`, type: "button", onclick: () => startUpdate(button) }, due ? "Get new prices" : "Update");
  fresh.replaceChildren(scan ? h("span", {}, `Prices of ${day(scan.price_date, { year: false })}`) : "", scan && !watching ? button : "");
}

function showBar(progress) {
  const count = progress.total > 1 ? ` ${number(progress.done, 0)} of ${number(progress.total, 0)}.` : "";
  bar.hidden = false;
  let fill = bar.querySelector("i");
  if (!fill) {
    fill = h("i");
    bar.replaceChildren(h("div", { class: "meter", role: "progressbar", "aria-label": "Update", "aria-valuemin": "0", "aria-valuemax": "100" }, fill), h("p", { "aria-live": "off" }));
  }
  fill.style.setProperty("width", `${progress.pct ?? 0}%`);
  bar.querySelector(".meter").setAttribute("aria-valuenow", Math.round(progress.pct ?? 0));
  bar.querySelector("p").textContent = `${progress.step || "Starting"}.${count}${left(progress.seconds_left)} You can keep reading.`;
}

/** Follow a running update until it ends, whoever started it. */
export async function follow() {
  if (watching) return;
  watching = true;
  showFresh();
  let missed = 0;
  let progress = null;
  while (missed < 10) {
    try {
      progress = await get("progress", null, { timeout: 8000 });
      missed = 0;
      if (!progress.running) break;
      showBar(progress);
    } catch {
      missed += 1;
    }
    await wait(1000);
  }
  watching = false;
  bar.hidden = true;
  bar.replaceChildren();
  if (missed >= 10) return;
  await changed();
  toast(progress?.message ?? "StockBot is up to date.");
}

export async function startUpdate(button) {
  if (button) button.disabled = true;
  try {
    await post("update");
    await wait(300);
    follow();
  } catch (error) {
    toast(error.message);
    if (button) button.disabled = false;
  }
}
