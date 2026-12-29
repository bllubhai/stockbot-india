// Writing down what the owner bought and sold. StockBot never places an order:
// these sheets only record what already happened in the broker's app.

import { h, day, number, plural, roughly, rupees, today } from "./dom.js";
import { get, post } from "./api.js";
import { closeSheet, field, findBox, openSheet, toast } from "./parts.js";
import { changed } from "./state.js";

const amount = (props) => h("input", { type: "number", inputmode: "decimal", min: "0", step: "any", ...props });

function form(submitText, controls, { ready, send }) {
  const problem = h("p", { class: "error", role: "alert", hidden: true });
  const button = h("button", { class: "btn main", type: "submit" }, submitText);
  return h("form", { novalidate: true, onsubmit: async (event) => {
    event.preventDefault();
    const wrong = ready();
    problem.hidden = !wrong;
    problem.textContent = wrong ?? "";
    if (wrong || button.disabled) return;
    button.disabled = true;
    try {
      await send();
    } catch (error) {
      problem.textContent = error.message;
      problem.hidden = false;
      button.disabled = false;
    }
  } }, controls, problem, h("div", { class: "actions" }, button, h("button", { class: "btn plain", type: "button", onclick: closeSheet }, "Cancel")));
}

const checkNumbers = (qty, price, date) => {
  if (!(Number(qty.value) > 0)) return "How many shares? Write a number above 0.";
  if (!Number.isInteger(Number(qty.value))) return "Shares are whole numbers, for example 5.";
  if (!(Number(price.value) > 0)) return "What was the price of one share?";
  if (!date.value) return "Which day was it?";
  if (date.value > today()) return "That day hasn't happened yet.";
  return null;
};

function total(qty, price, label) {
  const out = h("span", {}, "–");
  const add = () => { out.textContent = Number(qty.value) > 0 && Number(price.value) > 0 ? rupees(Number(qty.value) * Number(price.value)) : "–"; };
  qty.addEventListener("input", add);
  price.addEventListener("input", add);
  add();
  return h("div", { class: "sum" }, h("span", {}, label), out);
}

/** With a stock: record a purchase. Without one: first ask which company. */
export async function openBuy(stock) {
  if (!stock) {
    openSheet("Add a stock you own", h("p", {}, "Which company is it?"),
      h("div", { style: { "min-height": "330px", "margin-top": "18px" } }, findBox((found) => openBuy(found), { label: "Company", placeholder: "Company name or symbol…" })));
    return;
  }
  let details = null;
  try { details = await get("stock", { symbol: stock.symbol }); } catch { /* the form still works without it */ }
  const known = details?.stock ?? stock;
  const suggest = details?.suggest;
  const qty = amount({ step: "1", min: "1", value: suggest?.shares > 0 ? suggest.shares : null, placeholder: "10" });
  const price = amount({ value: known.price ?? null });
  const date = h("input", { type: "date", value: today(), max: today() });
  const charges = amount({ placeholder: "0" });
  const note = h("input", { type: "text", maxlength: "200", placeholder: known.verdict === "BUY" ? "StockBot said BUY" : "" });
  openSheet(`Buy ${known.name}`,
    h("p", {}, "First buy it in your broker app. Then write down here what you paid, and StockBot will watch it for you."),
    form("I bought it", [
      known.verdict && known.verdict !== "BUY" && h("p", { class: "tip warn" }, `StockBot says DON'T BUY: ${known.headline} You can still write it down.`),
      h("div", { class: "fields" }, field("Shares", qty), field("Price of one share", price), field("Day you bought", date)),
      suggest?.why && h("p", { class: "tip" }, suggest.why, (suggest.warnings ?? []).map((text) => ` ${text}`)),
      h("details", {}, h("summary", {}, "More details"), h("div", { class: "fields" }, field("Broker charges", charges, "Only if you know them"), field("Why you bought it", note, "For yourself, to read later"))),
      total(qty, price, "Total"),
    ], {
      ready: () => checkNumbers(qty, price, date),
      send: async () => {
        const answer = await post("buy", { symbol: known.symbol, qty: Number(qty.value), price: Number(price.value), on: date.value,
          charges: Number(charges.value) || 0, note: note.value.trim() || note.placeholder });
        await changed();
        if (answer.warnings?.length) {
          openSheet("Saved, but please check this", answer.warnings.map((text) => h("p", {}, text)),
            h("div", { class: "actions" }, h("a", { class: "btn main", href: "#/mine", onclick: closeSheet }, "See My stocks")));
          return;
        }
        closeSheet();
        toast(`${known.name} is in My stocks. StockBot is watching it now. `, h("a", { href: "#/mine" }, "See it"));
      },
    }));
}

export function openSell(position) {
  const qty = amount({ step: "1", min: "1", max: position.qty, value: position.qty });
  const price = amount({ value: position.price ?? null });
  const date = h("input", { type: "date", value: today(), max: today() });
  const charges = amount({ placeholder: "0" });
  openSheet(`Sell ${position.name}`,
    h("p", {}, "First sell it in your broker app. Then write down here what you got."),
    form("I sold it", [
      h("div", { class: "fields" }, field("Shares", qty, `You own ${number(position.qty, 0)}`), field("Price of one share", price), field("Day you sold", date)),
      h("details", {}, h("summary", {}, "More details"), h("div", { class: "fields" }, field("Broker charges", charges, "Only if you know them"))),
      total(qty, price, "You get about"),
    ], {
      ready: () => checkNumbers(qty, price, date) ?? (Number(qty.value) > position.qty ? `You own ${plural(position.qty, "share")}. You can't sell more than that.` : null),
      send: async () => {
        const answer = await post("sell", { symbol: position.symbol, qty: Number(qty.value), price: Number(price.value), on: date.value, charges: Number(charges.value) || 0 });
        await changed();
        closeSheet();
        const gain = (answer.sales ?? []).reduce((sum, sale) => sum + (sale.gain ?? 0), 0);
        const tax = answer.tax?.tax_now;
        toast(`Sale saved. You ${gain >= 0 ? "made" : "lost"} ${roughly(Math.abs(gain))}.${tax > 0 ? ` Keep about ${roughly(tax)} aside for tax.` : ""}`);
      },
    }));
}

/** Correct or remove purchases that were typed wrongly. */
export function openFix(position) {
  const redo = async (work, message) => {
    await work();
    await changed();
    closeSheet();
    toast(message);
  };
  openSheet(`Your purchases of ${position.name}`, h("p", {}, "Change a number that was typed wrongly, or remove a purchase that never happened."),
    position.lots.map((lot) => {
      const qty = amount({ step: "1", min: "1", value: lot.qty_bought ?? lot.qty });
      const price = amount({ value: lot.price });
      const date = h("input", { type: "date", value: lot.on, max: today() });
      const remove = h("button", { class: "btn plain", type: "button", onclick: async () => {
        if (remove.dataset.sure !== "yes") {
          remove.dataset.sure = "yes";
          remove.textContent = "Yes, remove it";
          return;
        }
        try { await redo(() => post("lot/delete", { id: lot.id }), "Purchase removed."); } catch (error) { remove.textContent = error.message; }
      } }, "Remove this purchase");
      const box = form("Save", [h("h3", {}, `Bought on ${day(lot.on)}`), h("div", { class: "fields" }, field("Shares", qty), field("Price of one share", price), field("Day", date))], {
        ready: () => checkNumbers(qty, price, date),
        send: () => redo(() => post("lot/edit", { id: lot.id, qty: Number(qty.value), price: Number(price.value), on: date.value }), "Purchase corrected."),
      });
      box.querySelector(".actions .plain").replaceWith(remove);
      return box;
    }));
}

export async function toggleSave(stock, button) {
  const saved = button.dataset.saved === "yes";
  button.disabled = true;
  try {
    await post(saved ? "unsave" : "save", { symbol: stock.symbol });
    stock.saved = !saved;
    markSaved(button, !saved);
    toast(saved ? `${stock.name} is no longer saved.` : `${stock.name} is saved under My stocks.`);
    await changed();
  } catch (error) {
    toast(error.message);
  }
  button.disabled = false;
}

export function saveButton(stock) {
  const button = h("button", { class: "btn", type: "button", onclick: () => toggleSave(stock, button) });
  markSaved(button, Boolean(stock.saved));
  return button;
}
function markSaved(button, saved) {
  button.dataset.saved = saved ? "yes" : "no";
  button.textContent = saved ? "Saved ✓" : "Save for later";
}

