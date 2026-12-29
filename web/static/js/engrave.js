// The engraved pattern on every certificate. Like a banknote's, it is drawn from
// a number: here the company's own symbol, so a company always has the same
// pattern and no two look alike.

import { s } from "./dom.js";

function seeded(text) {
  let n = 2166136261;
  for (const c of text) n = Math.imul(n ^ c.codePointAt(0), 16777619);
  return (low, high) => {
    n = Math.imul(n ^ (n >>> 13), 1540483477) >>> 0;
    n ^= n >>> 15;
    return low + ((n >>> 0) % (high - low + 1));
  };
}

function ring(radius, height, lobes, twist, phase, points) {
  let d = "";
  for (let i = 0; i < points; i += 1) {
    const a = (i / points) * Math.PI * 2;
    const r = radius + height * Math.sin(lobes * a + phase) + height * 0.32 * Math.sin(lobes * twist * a - phase);
    d += `${i ? "L" : "M"}${(r * Math.cos(a)).toFixed(1)} ${(r * Math.sin(a)).toFixed(1)}`;
  }
  return `${d}Z`;
}

export function rosette(symbol, { fine = true } = {}) {
  const pick = seeded(symbol);
  const rings = fine ? [[196, 30], [128, 34], [62, 30]] : [[176, 46], [88, 46]];
  const lines = rings.flatMap(([radius, height]) => {
    const lobes = pick(7, 19);
    const depth = height - pick(0, 8);
    const count = fine ? pick(9, 13) : 7;
    const twist = pick(2, 4);
    return Array.from({ length: count }, (_, k) =>
      s("path", { d: ring(radius, depth, lobes, twist, (k / count) * Math.PI * 2, fine ? 540 : 260) }));
  });
  return s("svg", { class: "rosette", viewBox: "-240 -240 480 480", "aria-hidden": "true" }, lines);
}

export function wave(symbol) {
  const pick = seeded(`${symbol}~`);
  const long = pick(30, 48);
  const slow = pick(130, 210);
  const lines = Array.from({ length: 9 }, (_, k) => {
    let d = "";
    for (let x = 0; x <= 1000; x += 5) {
      d += `${x ? "L" : "M"}${x} ${(28 + 22 * Math.sin(x / long + k * 0.7) * Math.cos(x / slow + k * 0.35)).toFixed(1)}`;
    }
    return s("path", { d });
  });
  return s("svg", { class: "wave", viewBox: "0 0 1000 56", preserveAspectRatio: "none", "aria-hidden": "true" }, lines);
}
