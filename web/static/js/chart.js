// A line chart with one scale, a crosshair, keyboard reading and a table behind it.

import { h, s, day } from "./dom.js";

const PAD = { top: 14, right: 92, bottom: 26, left: 8 };

function ticks(low, high, count = 4) {
  const rough = (high - low) / count || 1;
  const size = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * size).find((m) => m >= rough);
  const out = [];
  for (let v = Math.ceil(low / step) * step; v <= high + step / 1e6; v += step) out.push(v);
  return out;
}

/**
 * series: [{ name, values, color, soft }]   values line up with dates, null = no value
 * marks:  [{ date, value, text }]           for example the day it was bought
 */
export function lineChart({ dates, series, marks = [], format, height = 280, label }) {
  const root = h("figure", { class: "chart" });
  const plot = h("div", { class: "chart-plot", tabindex: "0", role: "img", "aria-label": label });
  const tip = h("div", { class: "chart-tip", hidden: true });
  const rows = h("div", { class: "chart-table", hidden: true });
  const toggle = h("button", { class: "link", type: "button", "aria-expanded": "false", onclick: () => {
    const open = rows.hidden;
    if (open && !rows.firstChild) rows.append(table());
    rows.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
    toggle.textContent = open ? "Hide the table" : "Show as a table";
  } }, "Show as a table");
  root.append(plot, h("figcaption", {}, h("div", { class: "legend" }, series.map((line) =>
    h("span", {}, h("i", { class: line.soft ? "soft" : "", style: { "--c": line.color } }), line.name))), toggle), rows);

  let at = null;
  let draw = () => {};

  function table() {
    const step = Math.max(1, Math.floor(dates.length / 52));
    const picked = dates.map((_, i) => i).filter((i) => (dates.length - 1 - i) % step === 0).reverse();
    return h("table", {}, h("thead", {}, h("tr", {}, h("th", { scope: "col" }, "Date"), series.map((l) => h("th", { scope: "col", class: "num" }, l.name)))),
      h("tbody", {}, picked.map((i) => h("tr", {}, h("td", {}, day(dates[i])), series.map((l) => h("td", { class: "num" }, format(l.values[i])))))));
  }

  function render(width) {
    const all = series.flatMap((l) => l.values).concat(marks.map((m) => m.value)).filter((v) => Number.isFinite(v));
    if (!all.length || width < 60) return;
    let low = Math.min(...all);
    let high = Math.max(...all);
    const room = (high - low || high || 1) * 0.06;
    low = Math.max(0, low - room);
    high += room;
    const right = width - PAD.right;
    const bottom = height - PAD.bottom;
    const x = (i) => PAD.left + (dates.length < 2 ? 0 : (i / (dates.length - 1)) * (right - PAD.left));
    const y = (v) => bottom - ((v - low) / (high - low)) * (bottom - PAD.top);

    const grid = ticks(low, high).map((v) => s("g", {},
      s("line", { class: "grid", x1: PAD.left, x2: right, y1: y(v), y2: y(v) }),
      s("text", { class: "tick", x: PAD.left + 2, y: y(v) - 5 }, format(v, true))));

    const months = [];
    dates.forEach((d, i) => {
      if (i && d.slice(0, 7) !== dates[i - 1].slice(0, 7)) months.push(i);
    });
    const every = Math.ceil(months.length / Math.max(2, Math.floor((right - PAD.left) / 92)));
    const axis = months.filter((_, i) => i % every === 0).filter((i) => x(i) < right - 20).map((i) =>
      s("text", { class: "tick", x: x(i), y: height - 7 }, new Date(`${dates[i]}T12:00:00`).toLocaleDateString("en-GB", { month: "short", year: "2-digit" })));

    const lines = series.map((line) => {
      let d = "";
      let pen = false;
      line.values.forEach((v, i) => {
        if (!Number.isFinite(v)) { pen = false; return; }
        d += `${pen ? "L" : "M"}${x(i).toFixed(1)} ${y(v).toFixed(1)}`;
        pen = true;
      });
      return s("path", { class: line.soft ? "line soft" : "line", d, style: { stroke: line.color } });
    });

    // Names at the ends of the lines, kept apart when the lines finish close together.
    const ends = series.map((line) => {
      let i = line.values.length - 1;
      while (i >= 0 && !Number.isFinite(line.values[i])) i -= 1;
      return i < 0 ? null : { line, i, v: line.values[i], at: y(line.values[i]) };
    }).filter(Boolean).sort((a, b) => a.at - b.at);
    ends.forEach((e, k) => { e.text = Math.max(PAD.top + 8, k ? Math.max(e.at, ends[k - 1].text + 32) : e.at); });
    const over = ends.length ? ends.at(-1).text + 14 - bottom : 0;
    if (over > 0) ends.forEach((e) => { e.text -= over; });
    const names = ends.map((e) => s("g", {},
      s("circle", { class: "end", cx: x(e.i), cy: e.at, r: 4, style: { fill: e.line.color } }),
      s("text", { class: "end-name", x: right + 12, y: e.text }, e.line.short ?? e.line.name),
      s("text", { class: "end-value", x: right + 12, y: e.text + 15 }, format(e.v))));

    const bought = marks.map((m) => {
      let i = dates.findIndex((d) => d >= m.date);
      if (i < 0) i = dates.length - 1;
      const left = x(i) > right - 110;
      return s("g", {},
        s("line", { class: "mark-line", x1: x(i), x2: x(i), y1: PAD.top, y2: bottom }),
        s("circle", { class: "mark", cx: x(i), cy: y(m.value), r: 5 }),
        s("text", { class: "mark-name", x: x(i) + (left ? -9 : 9), y: PAD.top + 9, "text-anchor": left ? "end" : "start" }, m.text));
    });

    const cross = s("g", { class: "cross", visibility: "hidden" },
      s("line", { y1: PAD.top, y2: bottom }), series.map((l) => s("circle", { r: 4.5, style: { fill: l.color } })));
    plot.replaceChildren(s("svg", { width, height, viewBox: `0 0 ${width} ${height}`, "aria-hidden": "true" }, grid, axis, lines, bought, names, cross), tip);

    draw = (i) => {
      at = i;
      const off = i == null;
      cross.setAttribute("visibility", off ? "hidden" : "visible");
      tip.hidden = off;
      if (off) return;
      const px = x(i);
      cross.firstChild.setAttribute("x1", px);
      cross.firstChild.setAttribute("x2", px);
      series.forEach((l, k) => {
        const dot = cross.children[k + 1];
        const v = l.values[i];
        dot.setAttribute("visibility", Number.isFinite(v) ? "inherit" : "hidden");
        if (Number.isFinite(v)) { dot.setAttribute("cx", px); dot.setAttribute("cy", y(v)); }
      });
      tip.replaceChildren(h("b", {}, day(dates[i])), ...series.map((l) =>
        h("span", {}, h("i", { style: { "--c": l.color } }), l.name, h("em", {}, format(l.values[i])))));
      const box = tip.offsetWidth;
      tip.style.setProperty("left", `${px + 14 + box > width ? px - box - 14 : px + 14}px`);
    };
    const nearest = (event) => {
      const box = plot.getBoundingClientRect();
      const share = (event.clientX - box.left - PAD.left) / (right - PAD.left);
      return Math.max(0, Math.min(dates.length - 1, Math.round(share * (dates.length - 1))));
    };
    plot.onpointermove = (event) => draw(nearest(event));
    plot.onpointerdown = (event) => draw(nearest(event));
    plot.onpointerleave = () => draw(null);
    plot.onblur = () => draw(null);
    plot.onkeydown = (event) => {
      const step = { ArrowLeft: -1, ArrowRight: 1, PageUp: -20, PageDown: 20 }[event.key];
      if (!step) return;
      event.preventDefault();
      draw(Math.max(0, Math.min(dates.length - 1, (at ?? dates.length - 1) + step)));
    };
  }

  new ResizeObserver(([entry]) => render(Math.floor(entry.contentRect.width))).observe(plot);
  return root;
}
