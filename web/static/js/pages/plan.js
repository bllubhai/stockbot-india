// Money plan: about ten plain questions, then what to do with the money, in order.

import { h, percent, plural, roughly, today } from "../dom.js";
import { get, post } from "../api.js";
import { changed } from "../state.js";
import { field, toast } from "../parts.js";

export async function plan() {
  const data = await get("plan");
  const page = h("div", {});
  draw(page, data, !data.plan);
  return { page };
}

function draw(page, data, asking) {
  page.replaceChildren(...(asking ? questions(page, data) : result(page, data)));
}

function questions(page, data) {
  const answers = data.answers ?? {};
  const inputs = {};
  const problem = h("div", { class: "error", role: "alert" });
  const button = h("button", { class: "btn main", type: "submit" }, "Show my plan");
  const form = h("form", { novalidate: true, style: { "max-width": "620px", gap: "24px" }, onsubmit: async (event) => {
    event.preventDefault();
    button.disabled = true;
    problem.replaceChildren();
    try {
      const saved = await post("plan", { answers: Object.fromEntries(Object.entries(inputs).map(([id, read]) => [id, read()]).filter(([, value]) => value !== null)) });
      await changed();
      draw(page, saved, false);
      window.scrollTo(0, 0);
      toast("Your plan is saved on this computer only.");
    } catch (error) {
      const list = error.body?.problems ?? [error.message];
      problem.replaceChildren(...list.map((text) => h("p", {}, text)));
      button.disabled = false;
    }
  } }, data.questions.map((q) => ask(q, answers[q.id], inputs)), problem,
  h("div", { class: "actions", style: { "margin-top": 0 } }, button, data.plan && h("button", { class: "btn plain", type: "button", onclick: () => draw(page, data, false) }, "Cancel")));
  return [h("div", { class: "head" }, h("div", {}, h("h1", {}, "What should your money do first?"),
    h("p", {}, "Answer these once. StockBot then works out how much is safe to put in shares, and how much in one company. Your answers stay on this computer."))), form];
}

const choice = (option) => (typeof option === "object" ? [option.value, option.label ?? option.text ?? option.value] : [option, option]);

function ask(q, value, inputs) {
  const hint = q.help;
  if (q.type === "choice" || q.type === "yesno") {
    const options = q.type === "yesno" ? [[true, "Yes"], [false, "No"]] : q.options.map(choice);
    let picked = value ?? null;
    const buttons = options.map(([v, text]) => h("button", { class: "chip", type: "button", "aria-pressed": String(v === picked), onclick: () => {
      picked = v;
      buttons.forEach((b, i) => b.setAttribute("aria-pressed", String(options[i][0] === picked)));
    } }, text));
    inputs[q.id] = () => picked;
    return h("div", { class: "field", role: "group", "aria-label": q.text }, h("span", {}, q.text), h("div", { class: "chips" }, buttons), hint && h("small", {}, hint));
  }
  const input = q.type === "date"
    ? h("input", { type: "date", min: today(), value: value ?? null })
    : h("input", { type: "number", inputmode: "decimal", min: "0", step: "any", value: value ?? null, placeholder: q.type === "money" ? "₹" : null });
  inputs[q.id] = () => (input.value === "" ? null : q.type === "date" ? input.value : Number(input.value));
  return field(q.optional ? `${q.text} (you can skip this)` : q.text, input, hint);
}

function result(page, data) {
  const p = data.plan;
  const again = h("button", { class: "btn", type: "button", onclick: () => draw(page, data, true) }, "Change my answers");
  return [
    h("div", { class: "head" }, h("div", {}, h("h1", {}, p.headline)), again),
    data.needs_review && h("div", { class: "banner" }, "It has been a year since you answered. Check that your answers are still true."),
    (p.warnings ?? []).map((text) => h("p", { class: "tip warn", style: { "margin-bottom": "12px" } }, text)),
    h("div", { class: "split" },
      h("section", {}, h("h2", { style: { "margin-bottom": "18px" } }, "In this order"), h("ol", { class: "steps" }, p.steps.map((step) =>
        h("li", { class: step.done ? "done" : "" }, step.amount > 0 && h("span", { class: "amount" }, roughly(step.amount)), h("b", {}, step.title), h("p", {}, step.why))))),
      h("section", { class: "panel" }, h("h2", {}, p.stock_money > 0 ? "Your limits for shares" : "No shares yet"),
        p.stock_money > 0
          ? h("dl", { class: "facts", style: { "grid-template-columns": "1fr", "margin-top": "8px" } },
            row("All shares together", `${roughly(p.stock_money)} (${percent(p.stock_share_pct, { digits: 0 })} of this money)`), row("Most in one company", roughly(p.max_per_stock)), row("Most companies", plural(p.max_stocks, "company", "companies")))
          : h("p", { class: "quiet", style: { "margin-top": "8px" } }, p.why_no_shares ? `${p.why_no_shares[0].toUpperCase()}${p.why_no_shares.slice(1)}.` : "Finish the other steps first.", " You can still use Discover and save stocks for later."),
        h("p", { class: "quiet small", style: { "margin-top": "14px" } }, "These limits are careful starting rules, not proven best ones. StockBot is not a licensed adviser, and it never stops you from buying: it only warns you."))),
  ].flat().filter(Boolean);
}

const row = (name, value) => h("div", {}, h("dt", {}, name), h("dd", {}, value));
