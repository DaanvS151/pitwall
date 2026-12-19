// 90s JDM ignition + instrument cluster. Turn the key like an old car: LOCK -> ACC (the clock LCD comes on) -> ON (the
// orange backlight warms up, bulb check, the fuel pump primes, the fuel needle creeps up, ABS/SRS go out after their
// self-test) -> START (spring-loaded; hold it: the starter cranks, the voltage sags so the backlight dims and flickers)
// -> the engine catches (oil lamp out, then the charge lamp, volts up) and the wake goes out: POST /api/wake (pitwall
// -> Shakedown -> MEDIASERVER -> Wake-on-LAN). /api/workstation is then watched while the engine warms up: cold fast
// idle that comes down as the temperature needle climbs, until Redline is up: two flashes of the hazards ("thank you")
// and the green PC ON lamp. Sounds are synthesised (Web Audio), nothing is downloaded. The spare key swings on
// the split ring.
"use strict";

const NS = "http://www.w3.org/2000/svg";
const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const body = document.body, sayEl = document.getElementById("say"), subEl = document.getElementById("sub");
const dials = document.getElementById("dials"), ign = document.getElementById("ign"), ctl = document.getElementById("keyctl");
const cluster = document.querySelector(".cluster");
const DET = [0, 30, 60, 95], NAMES = ["LOCK", "ACC", "ON", "START"];   // key angles (degrees, clockwise from up)
const START_ZONE = 80, CRANK_MS = 1150, POLL_MS = 4000, POLL_MAX = 45, FUEL = .78;
const el = (parent, tag, attrs = {}, text) => {
  const n = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  if (text != null) n.textContent = text;
  parent.append(n); return n;
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const rad = (a) => a * Math.PI / 180;
const r1 = (n) => Math.round(n * 10) / 10;

// ---- the cluster: tach, speedo, four small gauges, warning lamps and an amber LCD in a binnacle --------------------
// Two layouts from the same parts: wide (tach and speedo side by side) and tall (phones: the tach alone, the small
// gauges in the corners). The state lives outside the drawing, so rotating a phone redraws without losing a needle.
const LEFT = "M2.5 12L10 5v4.2h11.5v5.6H10V19z", RIGHT = "M21.5 12L14 5v4.2H2.5v5.6H14V19z";
const LAMP = {       // colour (a amber, r red, g green, b blue), width, text, or an icon on a 24-unit grid, kind
  abs: ["a", 30, "ABS"], tcs: ["a", 30, "TCS"], srs: ["r", 30, "SRS"], eps: ["a", 30, "EPS"], brake: ["r", 42, "BRAKE"],
  bat: ["r", 26, null, "M4 8h16v10H4z M7 5.5h3V8H7z M14 5.5h3V8h-3z M7 13h3.5 M13.5 13h3.5 M15.25 11.25v3.5"],
  oil: ["r", 26, null, "M2.5 14.5l2-3.5h8l2 2 5.5-2.5-1 2-4.5 4.5H4z M8.5 11V8.5 M6.5 8.5h4 M21 15.5c0 1 .7 1.5.7 2.2a.7.7 0 0 1-1.4 0c0-.7.7-1.2.7-2.2z"],
  eng: ["a", 26, null, "M3 10h2V8h3V6.5h7V8h2l2 2h2v5.5h-2l-2 2H8l-2-2H3z M8.5 6.5v-2h6v2"],
  beam: ["b", 26, null, "M11 6C6.5 6 4.5 8.7 4.5 12s2 6 6.5 6c1.6 0 2.6-2.7 2.6-6S12.6 6 11 6z M16 7.5h5.5 M16 10.5h5.5 M16 13.5h5.5 M16 16.5h5.5"],
  left: ["g", 26, null, LEFT, "arrow"], right: ["g", 26, null, RIGHT, "arrow"],
  pc: ["g", 58, "PC ON"],
};
const BULB = ["abs", "tcs", "srs", "eps", "brake", "bat", "oil", "eng"];   // lit for the bulb check at ON
const CHARGE = ["brake", "bat", "oil", "eng"];                             // stay lit until the engine runs
const SMALL = {
  temp: { min: 0, max: 1, step: .25, major: .5, ends: ["C", "H"], word: "TEMP", red: [.82, 1] },
  fuel: { min: 0, max: 1, step: .25, major: .5, ends: ["E", "F"], word: "FUEL", red: [0, .12] },
  oil: { min: 0, max: 8, step: 2, major: 4, ends: ["0", "8"], word: "OIL", unit: "kg/cm²" },
  volt: { min: 8, max: 16, step: 2, major: 4, ends: ["8", "16"], word: "VOLT" },
};
const WIDE = {
  w: 720, h: 330, shell: "M14 82C14 36 40 22 92 18Q360 -6 628 18C680 22 706 36 706 82V290Q706 322 672 322H48Q14 322 14 290Z",
  rpm: [250, 186, 120], kmh: [486, 186, 108],
  small: { temp: [76, 114, 44], oil: [76, 238, 44], fuel: [644, 114, 44], volt: [644, 238, 44] },
  rows: [[372, 14, ["abs", "tcs", "srs", "eps"]], [372, 38, ["brake", "bat", "oil", "eng"]], [372, 64, ["left", "beam", "right"]]],
  pc: [486, 218], lcd: [486, 246, 92],
};
const TALL = {
  w: 440, h: 330, shell: "M10 70C10 32 30 20 70 17Q220 -1 370 17C410 20 430 32 430 70V298Q430 322 406 322H34Q10 322 10 298Z",
  rpm: [220, 194, 122], kmh: null,
  small: { temp: [54, 132, 38], oil: [54, 250, 38], fuel: [386, 132, 38], volt: [386, 250, 38] },
  rows: [[220, 21, ["abs", "tcs", "srs", "eps", "bat", "oil", "eng"]], [54, 56, ["left"]], [386, 56, ["right"]], [54, 296, ["beam"]], [386, 296, ["brake"]]],
  pc: [220, 231], lcd: [220, 259, 100],
};
const val = { rpm: 0, kmh: 0, temp: 0, fuel: 0, oil: 0, volt: 8 }, needles = {}, lampEls = {}, lampOn = new Set();
let layout = null, lcdEl = null, lcdLit = false, lcdWord = "";
const narrow = window.matchMedia("(max-width: 620px)");
const pt = (cx, cy, r, a) => [r1(cx + r * Math.sin(rad(a))), r1(cy - r * Math.cos(rad(a)))];
const arc = (cx, cy, r, a1, a2) => { const [x1, y1] = pt(cx, cy, r, a1), [x2, y2] = pt(cx, cy, r, a2); return `M${x1} ${y1}A${r} ${r} 0 ${a2 - a1 > 180 ? 1 : 0} 1 ${x2} ${y2}`; };

function gauge(name, cx, cy, r, o) {
  const A = (v) => o.a0 + (Math.max(o.min, Math.min(o.max, v)) - o.min) / (o.max - o.min) * (o.a1 - o.a0);
  const g = el(dials, "g", { class: "gauge" });
  el(g, "circle", { cx, cy, r, class: "well" }); el(g, "circle", { cx, cy, r: r - 3, class: "glow" });
  const ink = el(g, "g", { class: "ink" });                     // everything the backlight shines through
  if (o.red) el(ink, "path", { class: "zone", d: arc(cx, cy, r1(r * .91), A(o.red[0]), A(o.red[1])), "stroke-width": r1(r * (o.small ? .09 : .07)) });
  const n = Math.round((o.max - o.min) / o.step), per = Math.round(o.major / o.step);
  for (let i = 0; i <= n; i++) {
    const v = o.min + i * o.step, a = A(v), major = i % per === 0, red = !!o.red && v >= o.red[0] - 1e-9 && v <= o.red[1] + 1e-9;
    const [x1, y1] = pt(cx, cy, r * .95, a), [x2, y2] = pt(cx, cy, r * (major ? .8 : .87), a);
    el(ink, "line", { x1, y1, x2, y2, class: "tk" + (red ? " red" : ""), "stroke-width": major ? (o.small ? 2.2 : 3.2) : 1.6 });
    if (major && o.label) { const [x, y] = pt(cx, cy, r * .67, a); el(ink, "text", { x, y, class: "nm" + (red ? " red" : ""), style: `font-size:${r1(r * o.num)}px` }, o.label(v)); }
  }
  (o.text || []).forEach(([t, x, y, cls, size]) => el(ink, "text", { x, y: r1(y), class: cls, style: `font-size:${r1(size)}px` }, t));
  const nd = el(g, "g", { class: "needle fast" + (o.small ? " small" : "") });
  nd.style.transformOrigin = `${cx}px ${cy}px`;
  el(nd, "line", { x1: cx, y1: r1(cy + r * (o.small ? .12 : .16)), x2: cx, y2: r1(cy - r * (o.small ? .76 : .88)) });
  el(g, "circle", { cx, cy, r: o.small ? 4.5 : r1(r * .09), class: "hub" });
  needles[name] = { g: nd, A }; nd.style.transform = `rotate(${r1(A(val[name]))}deg)`;
}
function lamp(name, x, y) {
  const [c, w, text, icon, kind] = LAMP[name];
  const g = el(dials, "g", { class: `lamp ${c} ${kind || (text ? "txt" : "icon")}` + (lampOn.has(name) ? " on" : "") });
  el(g, "rect", { x, y, width: w, height: 20, rx: 3 });
  if (text) el(g, "text", { x: r1(x + w / 2), y: y + 10.5 }, text);
  else el(g, "path", { d: icon, transform: `translate(${r1(x + w / 2 - 9.6)} ${y + .4}) scale(.8)` });
  lampEls[name] = g;
}
function build() {
  const L = narrow.matches ? TALL : WIDE; if (L === layout) return; layout = L;
  for (const k of Object.keys(needles)) delete needles[k];
  dials.replaceChildren(); dials.setAttribute("viewBox", `0 0 ${L.w} ${L.h}`);
  const defs = el(dials, "defs");
  const well = el(defs, "radialGradient", { id: "well", cx: "50%", cy: "42%", r: "62%" });
  [["0", "#1a1715"], [".8", "#0d0b0a"], ["1", "#040404"]].forEach(([o, c]) => el(well, "stop", { offset: o, "stop-color": c }));
  const bleed = el(defs, "radialGradient", { id: "bleed" });
  [["0", 0], [".62", .03], [".9", .14], ["1", .03]].forEach(([o, a]) => el(bleed, "stop", { offset: o, "stop-color": "#ff7a22", "stop-opacity": a }));
  const hood = el(defs, "linearGradient", { id: "hood", x1: 0, y1: 0, x2: 0, y2: 1 });
  [["0", .7], [".3", 0]].forEach(([o, a]) => el(hood, "stop", { offset: o, "stop-color": "#000", "stop-opacity": a }));
  el(dials, "path", { d: L.shell, class: "binnacle" });
  for (const [name, [cx, cy, r]] of Object.entries(L.small)) {
    const o = SMALL[name], [lx, ly] = pt(cx, cy, r * .62, -80), [rx] = pt(cx, cy, r * .62, 80);
    const text = [[o.ends[0], lx, ly, "lbl", r * .24], [o.ends[1], rx, ly, "lbl", r * .24], [o.word, cx, cy + r * .44, "lbl", r * .21]];
    if (o.unit) text.push([o.unit, cx, cy + r * .66, "lbl", r * .16]);
    gauge(name, cx, cy, r, { ...o, small: true, a0: -58, a1: 58, text });
  }
  const [tx, ty, tr] = L.rpm;
  gauge("rpm", tx, ty, tr, { min: 0, max: 9000, step: 500, major: 1000, a0: -125, a1: 125, num: .19, label: (v) => v / 1000, red: [8000, 9000],
    text: [["×1000r/min", tx, ty - tr * .42, "lbl", tr * .09], ["REDLINE", tx, ty - tr * .27, "badge", tr * .1]] });
  if (L.kmh) {
    const [sx, sy, sr] = L.kmh;
    gauge("kmh", sx, sy, sr, { min: 0, max: 180, step: 10, major: 20, a0: -125, a1: 125, num: .15, label: (v) => v, text: [["km/h", sx, sy - sr * .4, "lbl", sr * .1]] });
  }
  el(dials, "path", { d: L.shell, class: "hood" });            // the binnacle hood shades the top of the dials
  for (const [cx, y, names] of L.rows) {
    let x = cx - (names.reduce((s, n) => s + LAMP[n][1], 0) + 3 * (names.length - 1)) / 2;
    for (const n of names) { lamp(n, r1(x), y); x += LAMP[n][1] + 3; }
  }
  lamp("pc", L.pc[0] - 29, L.pc[1] - 10);
  const [lx, ly, lw] = L.lcd;
  el(dials, "rect", { x: lx - lw / 2, y: ly - 12, width: lw, height: 24, rx: 3, class: "lcd" });
  lcdEl = el(dials, "text", { x: lx, y: ly + 1, class: "lcdtx" }); lcdShow();
  requestAnimationFrame(() => requestAnimationFrame(() => Object.values(needles).forEach((n) => n.g.classList.remove("fast"))));
}
function setG(name, v, mode) {           // mode: "" springy (default), "fast" no easing, "slow" a lazy needle, "drop" falls to the pin
  val[name] = v; const n = needles[name]; if (!n) return;
  ["fast", "slow", "drop"].forEach((m) => n.g.classList.toggle(m, m === mode));
  n.g.style.transform = `rotate(${r1(n.A(v))}deg)`;
}
const setRpm = (rpm, smooth) => setG("rpm", rpm, smooth ? "" : "fast");
function setLamp(names, on) { [].concat(names).forEach((n) => { if (on) lampOn.add(n); else lampOn.delete(n); lampEls[n]?.classList.toggle("on", on); }); }
const backlight = (on) => { cluster.dataset.bl = on ? "on" : "off"; };
const clock = () => new Date().toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
function lcdShow() { cluster.dataset.lcd = lcdLit ? "on" : "off"; if (lcdEl) lcdEl.textContent = lcdLit ? (lcdWord || clock()) : ""; }

// ---- the ignition: a 90s key cylinder in the column shroud, seen from the driver's seat ----------------------------
// Simple 3D: the eye is a little above and to the left, so the bezel is an ellipse and the key head is a slab that shows
// more or less of its face as it turns. The green ring round the keyway is the old courtesy light (it fades at ON).
// A big split ring hangs from the key with the spare key on it; both swing when the key moves.
const VB_W = 360, VB_H = 340, CX = 180, CY = 140;
const AL = rad(24), BE = rad(14), ca = Math.cos(AL), sa = Math.sin(AL), cb = Math.cos(BE), sb = Math.sin(BE);
const PV = (x, y, z) => [x * cb + z * sb, y * ca + (z * cb - x * sb) * sa];             // a direction, projected
const P = (x, y, z) => { const [u, v] = PV(x, y, z); return [CX + u, CY + v]; };        // a point, projected
const f4 = (n) => n.toFixed(4);
const at = (z) => `matrix(${f4(cb)} ${f4(-sb * sa)} 0 ${f4(ca)} ${r1(CX + z * sb)} ${r1(CY + z * cb * sa)})`;   // the plane at depth z
const CAM = [-sb * ca, -sa], LIGHT = [-.5, -.86];        // toward the eye / the light (x, y parts are all a flat key needs)
const Z_FACE = 9, Z_PLUG = 4, HOLE_V = 52, RING = 24;
const halfW = (v) => v < 16 ? 9 + 33 * (1 - (1 - v / 16) ** 2) : v <= 40 ? 42 : 42 * Math.sqrt(Math.max(0, 1 - ((v - 40) / 22) ** 2));
const VS = [0, 2, 5, 9, 13, 16, 40, 45, 50, 54, 57, 59.5, 61, 62];
const NECK = { z0: Z_PLUG, th: 4, prof: [[-7, 0], [7, 0], [7, 9], [-7, 9]] };
const HEAD = { z0: Z_PLUG + 9, th: 8, prof: [...VS.map((v) => [halfW(v), v]), ...VS.slice().reverse().map((v) => [-halfW(v), v])] };
const poly = (pts) => "M" + pts.map(([x, y]) => `${r1(x)} ${r1(y)}`).join("L") + "Z";
function hull(pts) {                     // convex hull (monotone chain): the silhouette of a slab
  const q = pts.slice().sort((m, n) => m[0] - n[0] || m[1] - n[1]), cr = (o, m, n) => (m[0] - o[0]) * (n[1] - o[1]) - (m[1] - o[1]) * (n[0] - o[0]);
  const lo = [], up = [];
  for (const p of q) { while (lo.length > 1 && cr(lo[lo.length - 2], lo[lo.length - 1], p) <= 0) lo.pop(); lo.push(p); }
  for (const p of q.reverse()) { while (up.length > 1 && cr(up[up.length - 2], up[up.length - 1], p) <= 0) up.pop(); up.push(p); }
  return lo.slice(0, -1).concat(up.slice(0, -1));
}
{
  const d = el(ign, "defs");
  const grad = (tag, id, stops, attrs) => { const g = el(d, tag, { id, ...attrs }); stops.forEach(([o, c, op = 1]) => el(g, "stop", { offset: o, "stop-color": c, "stop-opacity": op })); };
  grad("linearGradient", "chrome", [["0", "#f6f3ec"], [".2", "#a7a39b"], [".42", "#f1ede5"], [".62", "#6c6862"], [".84", "#dcd8cf"], ["1", "#8e8a82"]], { x1: 0, y1: 0, x2: 1, y2: 1 });
  grad("linearGradient", "chromeSide", [["0", "#d6d1c8"], [".45", "#6a6660"], ["1", "#26241f"]], { x1: 0, y1: 0, x2: 0, y2: 1 });
  grad("linearGradient", "plastic", [["0", "#302f2c"], ["1", "#121211"]], { x1: 0, y1: 0, x2: 0, y2: 1 });
  grad("linearGradient", "bladeG", [["0", "#8a867f"], [".5", "#ece8e0"], ["1", "#76726b"]], { x1: 0, y1: 0, x2: 1, y2: 0 });
  grad("radialGradient", "boss", [["0", "#262522"], [".75", "#1a1917"], ["1", "#0e0e0d"]], { cx: "42%", cy: "36%", r: "68%" });
  grad("radialGradient", "faceBlack", [["0", "#1f1e1c"], [".8", "#121211"], ["1", "#090908"]], { cx: "40%", cy: "34%", r: "70%" });
  grad("radialGradient", "bore", [["0", "#000"], [".78", "#0b0b0a"], ["1", "#34322e"]], { cx: "58%", cy: "62%", r: "60%" });
  grad("radialGradient", "nickel", [["0", "#e2dfd8"], [".55", "#a4a098"], ["1", "#64615b"]], { cx: "36%", cy: "30%", r: "75%" });
  grad("radialGradient", "shroud", [["0", "#1d1c1a"], [".62", "#151513"], ["1", "#151513", 0]], { cx: "50%", cy: "45%", r: "50%" });
  grad("radialGradient", "fadeG", [["0", "#fff"], [".6", "#fff"], ["1", "#000"]], { cx: "50%", cy: "45%", r: "50%" });
  grad("radialGradient", "shadow", [["0", "#000", .7], [".75", "#000", .35], ["1", "#000", 0]], {});
  // moulded-plastic grain: a speckle bitmap made once (cheaper than an SVG noise filter on a phone)
  const cv = document.createElement("canvas"); cv.width = cv.height = 96; const g2 = cv.getContext("2d");
  for (let i = 0; i < 1500; i++) { const v = Math.random(); g2.fillStyle = v > .5 ? `rgba(255,255,255,${((v - .5) * .1).toFixed(3)})` : `rgba(0,0,0,${((.5 - v) * .4).toFixed(3)})`; g2.fillRect(Math.random() * 96, Math.random() * 96, 1.3, 1.3); }
  const pat = el(d, "pattern", { id: "grain", width: 96, height: 96, patternUnits: "userSpaceOnUse" });
  el(pat, "image", { href: cv.toDataURL(), width: 96, height: 96 });
  const m = el(d, "mask", { id: "fade" }); el(m, "ellipse", { cx: CX, cy: CY + 22, rx: 178, ry: 160, fill: "url(#fadeG)" });
}
// the column shroud, then the moulded boss the cylinder sits in
el(ign, "ellipse", { cx: CX, cy: CY + 22, rx: 178, ry: 160, class: "shroud" });
el(ign, "ellipse", { cx: CX, cy: CY + 22, rx: 178, ry: 160, class: "grain", mask: "url(#fade)" });
const face = (z) => el(ign, "g", { transform: at(z) });
el(face(-6), "circle", { r: 128, class: "boss-side" });
{
  const g = face(0);
  el(g, "circle", { r: 127, class: "boss" }); el(g, "circle", { r: 127, class: "grain" }); el(g, "circle", { r: 116, class: "moulding" });
  el(g, "circle", { cx: 5, cy: 9, r: 104, fill: "url(#shadow)" });
  const sc = el(g, "g", { transform: "translate(-100 66)" });   // the little screw by the cylinder
  el(sc, "circle", { r: 6.5, class: "screw" }); el(sc, "line", { x1: -4, y1: 2.5, x2: 4, y2: -2.5, class: "screw-slot" });
  const ip = (r, a) => [r1(r * Math.sin(rad(a))), r1(-r * Math.cos(rad(a)))];
  const [hx1, hy1] = ip(106, 8), [hx2, hy2] = ip(106, 80);
  el(g, "path", { class: "hint", d: `M${hx1} ${hy1} A106 106 0 0 1 ${hx2} ${hy2}` });
  const [ax, ay] = ip(106, 89), [bx, by] = ip(98, 78), [cx, cy] = ip(114, 78);
  el(g, "path", { class: "hint-head", d: `M${ax} ${ay}L${bx} ${by}L${cx} ${cy}Z` });
}
for (let z = 0; z < Z_FACE; z += 1.5) el(face(z), "circle", { r: 92, class: "bezel-side" });
const fg = face(Z_FACE);
el(fg, "circle", { r: 92, class: "trim" }); el(fg, "circle", { r: 85, class: "bface" });
el(fg, "path", { id: "lblArc", d: `M${r1(69 * Math.sin(rad(-40)))} ${r1(-69 * Math.cos(rad(-40)))}A69 69 0 0 1 ${r1(69 * Math.sin(rad(140)))} ${r1(-69 * Math.cos(rad(140)))}`, fill: "none" });
const posLabels = DET.map((a, i) => {
  const t = (r, da) => [r1(r * Math.sin(rad(a + da))), r1(-r * Math.cos(rad(a + da)))];
  const [p1x, p1y] = t(56, 0), [p2x, p2y] = t(63, -3.4), [p3x, p3y] = t(63, 3.4);
  el(fg, "path", { d: `M${p1x} ${p1y}L${p2x} ${p2y}L${p3x} ${p3y}Z`, class: "tick" + (i === 3 ? " start" : "") });
  const tx = el(fg, "text", { class: "pos" + (i === 3 ? " start" : "") });
  el(tx, "textPath", { href: "#lblArc", startOffset: r1(rad(a + 40) * 69), "text-anchor": "middle" }, NAMES[i]);
  return tx;
});
el(fg, "circle", { r: 51, class: "illum" });
el(fg, "circle", { r: 48, class: "bore" });
const pg = face(Z_PLUG);
el(pg, "circle", { r: 44, class: "plug" }); el(pg, "circle", { r: 39.5, class: "plug-ring" });
const slot = el(pg, "g"); el(slot, "rect", { x: -3.5, y: -27, width: 7, height: 54, rx: 2.5, class: "slot" });
// the key in the cylinder: metal neck, black head with the Pitwall stripes
const neckHull = el(ign, "path", { class: "neck-side" }), neckFace = el(ign, "path", { class: "neck-face" });
const ringBack = el(ign, "g"); el(ringBack, "circle", { cx: 0, cy: RING, r: RING, class: "ring" });
const headHull = el(ign, "path", { class: "head-side" }), headFace = el(ign, "g");
el(headFace, "path", { d: poly(HEAD.prof), class: "head-face" });
const sheen = el(headFace, "path", { d: poly(HEAD.prof), class: "sheen" });
el(headFace, "path", { d: poly(HEAD.prof.map(([u, v]) => [u * .88, 2.5 + v * .9])), class: "bevel" });
for (let i = 0; i < 3; i++) el(headFace, "path", { d: `M${-19 + i * 12} 38l7 0l7-17l-7 0z`, class: "stripe", opacity: [1, .7, .45][i] });
el(headFace, "circle", { cx: 0, cy: HOLE_V, r: 5, class: "hole" });
// the split ring through the key's hole (the top of it passes behind the head), and the spare key on it
const ringFront = el(ign, "g");
{
  const e = (deg) => [r1(RING * Math.sin(rad(deg))), r1(RING - RING * Math.cos(rad(deg)))];
  const [x1, y1] = e(40), [x2, y2] = e(320);
  el(ringFront, "path", { d: `M${x1} ${y1}A${RING} ${RING} 0 1 1 ${x2} ${y2}`, class: "ring" });
  const [x3, y3] = e(60), [x4, y4] = e(300);
  el(ringFront, "path", { d: `M${x3} ${y3 - 1.6}A${RING - 1.6} ${RING - 1.6} 0 1 1 ${x4} ${y4 - 1.6}`, class: "ring2" });
}
const spare = el(ign, "g");
{
  const k = el(spare, "g", { transform: "translate(0 -4)" });
  el(k, "path", { class: "blade", d: "M-5.5 46H5.5V96L1 104H-2V99L-5.5 95L-3 91L-5.5 87L-3 82L-5.5 77L-3 72L-5.5 66Z" });
  el(k, "line", { x1: 1.6, y1: 50, x2: 1.6, y2: 95, class: "groove" });
  el(k, "rect", { x: -7.5, y: 41, width: 15, height: 6, rx: 1.5, class: "skey" });
  el(k, "path", { class: "skey", d: "M0 0C13 0 19 6 19 18C19 30 13 38 7 42H-7C-13 38-19 30-19 18C-19 6-13 0 0 0Z" });
  el(k, "circle", { cx: 0, cy: 6, r: 3.4, class: "hole" });
  el(k, "rect", { x: -12.5, y: 13, width: 25, height: 16, rx: 4.5, class: "inlay" });
  for (let i = 0; i < 3; i++) el(k, "path", { d: `M${-9 + i * 6.2} 26.5l3.6 0l3.6-11l-3.6 0z`, class: "stripe", opacity: [1, .7, .45][i] });
}
let hole = [CX, CY];
function slabPts(part, dv, nv, s) {     // the slab's corner points on one face (s = -1 / +1) or both (s = 0)
  const out = [];
  for (const side of s ? [s] : [-1, 1]) {
    const k = side * part.th / 2;
    for (const [u, v] of part.prof) out.push(P(nv[0] * k + dv[0] * u, nv[1] * k + dv[1] * u, part.z0 + v));
  }
  return out;
}
function drawKey(a) {
  const t = rad(a), dv = [Math.sin(t), -Math.cos(t)], nv = [Math.cos(t), Math.sin(t)];
  const facing = nv[0] * CAM[0] + nv[1] * CAM[1] >= 0 ? 1 : -1;       // which flat side of the key the eye sees
  neckHull.setAttribute("d", poly(hull(slabPts(NECK, dv, nv, 0))));
  neckFace.setAttribute("d", poly(slabPts(NECK, dv, nv, facing)));
  headHull.setAttribute("d", poly(hull(slabPts(HEAD, dv, nv, 0))));
  let pd = PV(dv[0], dv[1], 0); const pz = PV(0, 0, 1), o = P(nv[0] * facing * HEAD.th / 2, nv[1] * facing * HEAD.th / 2, HEAD.z0);
  if (pd[0] * pz[1] - pd[1] * pz[0] < 0) pd = [-pd[0], -pd[1]];      // never show the badge mirrored
  headFace.setAttribute("transform", `matrix(${f4(pd[0])} ${f4(pd[1])} ${f4(pz[0])} ${f4(pz[1])} ${r1(o[0])} ${r1(o[1])})`);
  sheen.setAttribute("opacity", (.03 + Math.max(0, facing * (nv[0] * LIGHT[0] + nv[1] * LIGHT[1])) * .2).toFixed(3));
  slot.setAttribute("transform", `rotate(${r1(a)})`);
  hole = [o[0] + HOLE_V * pz[0], o[1] + HOLE_V * pz[1]];
}

// ---- sound (Web Audio, synthesised) -------------------------------------------------------------------------
const snd = {
  ctx: null, on: localStorage.getItem("pitwall-sound") !== "off",
  ready() { if (!this.on) return null; this.ctx ||= new (window.AudioContext || window.webkitAudioContext)(); if (this.ctx.state === "suspended") this.ctx.resume(); return this.ctx; },
  noise(c, secs) { const b = c.createBuffer(1, Math.ceil(c.sampleRate * secs), c.sampleRate); const d = b.getChannelData(0); for (let i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1; const s = c.createBufferSource(); s.buffer = b; return s; },
  click() { const c = this.ready(); if (!c) return; const n = this.noise(c, .03), f = c.createBiquadFilter(), g = c.createGain(); f.type = "bandpass"; f.frequency.value = 2600; f.Q.value = 3; g.gain.setValueAtTime(.35, c.currentTime); g.gain.exponentialRampToValueAtTime(.001, c.currentTime + .03); n.connect(f).connect(g).connect(c.destination); n.start(); },
  pump() { const c = this.ready(); if (!c) return; const o = c.createOscillator(), f = c.createBiquadFilter(), g = c.createGain(), t = c.currentTime; o.type = "square"; o.frequency.setValueAtTime(90, t); o.frequency.linearRampToValueAtTime(120, t + .25); f.type = "lowpass"; f.frequency.value = 380; g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(.05, t + .08); g.gain.linearRampToValueAtTime(.04, t + .7); g.gain.linearRampToValueAtTime(0, t + .9); o.connect(f).connect(g).connect(c.destination); o.start(t); o.stop(t + .95); },
  crank() {
    const c = this.ready(); if (!c) return () => {};
    const t = c.currentTime, o = c.createOscillator(), lfo = c.createOscillator(), lg = c.createGain(), g = c.createGain(), f = c.createBiquadFilter(), n = this.noise(c, 3), ng = c.createGain();
    o.type = "sawtooth"; o.frequency.value = 62; lfo.type = "square"; lfo.frequency.value = 8.5; lg.gain.value = .11; g.gain.value = .11;
    lfo.connect(lg).connect(g.gain); f.type = "lowpass"; f.frequency.value = 900; ng.gain.value = .035;
    o.connect(f); n.connect(ng).connect(f); f.connect(g).connect(c.destination); o.start(t); lfo.start(t); n.start(t);
    return () => { const e = c.currentTime; g.gain.cancelScheduledValues(e); g.gain.setValueAtTime(g.gain.value, e); g.gain.linearRampToValueAtTime(0, e + .08); [o, lfo, n].forEach((x) => x.stop(e + .1)); };
  },
  catch() {
    const c = this.ready(); if (!c) return; const t = c.currentTime;
    const o = c.createOscillator(), o2 = c.createOscillator(), f = c.createBiquadFilter(), g = c.createGain(), n = this.noise(c, 1.8), nf = c.createBiquadFilter(), ng = c.createGain();
    o.type = "sawtooth"; o2.type = "square"; [o, o2].forEach((x, i) => { x.frequency.setValueAtTime(34 + i * 1.5, t); x.frequency.exponentialRampToValueAtTime(105 + i * 3, t + .32); x.frequency.exponentialRampToValueAtTime(44 + i, t + 1.5); });
    f.type = "lowpass"; f.frequency.setValueAtTime(500, t); f.frequency.linearRampToValueAtTime(1400, t + .3); f.frequency.linearRampToValueAtTime(380, t + 1.6);
    g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(.3, t + .05); g.gain.exponentialRampToValueAtTime(.06, t + 1.2); g.gain.linearRampToValueAtTime(0, t + 1.8);
    nf.type = "lowpass"; nf.frequency.value = 260; ng.gain.setValueAtTime(.18, t); ng.gain.exponentialRampToValueAtTime(.001, t + 1.4);
    o.connect(f); o2.connect(f); f.connect(g).connect(c.destination); n.connect(nf).connect(ng).connect(c.destination);
    [o, o2, n].forEach((x) => { x.start(t); x.stop(t + 1.85); });
  },
  tick(hi) { const c = this.ready(); if (!c) return; const t = c.currentTime, n = this.noise(c, .025), f = c.createBiquadFilter(), g = c.createGain(); f.type = "bandpass"; f.frequency.value = hi ? 1900 : 1250; f.Q.value = 5; g.gain.setValueAtTime(.32, t); g.gain.exponentialRampToValueAtTime(.001, t + .028); n.connect(f).connect(g).connect(c.destination); n.start(t); },
  blip() {
    const c = this.ready(); if (!c) return; const t = c.currentTime, o = c.createOscillator(), o2 = c.createOscillator(), f = c.createBiquadFilter(), g = c.createGain();
    o.type = "sawtooth"; o2.type = "square";
    [o, o2].forEach((x, i) => { x.frequency.setValueAtTime(46 + i * 1.3, t); x.frequency.exponentialRampToValueAtTime(150 + i * 4, t + .22); x.frequency.exponentialRampToValueAtTime(48 + i, t + 1.1); });
    f.type = "lowpass"; f.frequency.setValueAtTime(500, t); f.frequency.linearRampToValueAtTime(1700, t + .22); f.frequency.linearRampToValueAtTime(420, t + 1.1);
    g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(.22, t + .06); g.gain.exponentialRampToValueAtTime(.05, t + .9); g.gain.linearRampToValueAtTime(0, t + 1.2);
    o.connect(f); o2.connect(f); f.connect(g).connect(c.destination); [o, o2].forEach((x) => { x.start(t); x.stop(t + 1.25); });
  },
  stall() { const c = this.ready(); if (!c) return; const t = c.currentTime, o = c.createOscillator(), f = c.createBiquadFilter(), g = c.createGain(); o.type = "sawtooth"; o.frequency.setValueAtTime(70, t); o.frequency.exponentialRampToValueAtTime(18, t + .7); f.type = "lowpass"; f.frequency.value = 400; g.gain.setValueAtTime(.18, t); g.gain.linearRampToValueAtTime(0, t + .75); o.connect(f).connect(g).connect(c.destination); o.start(t); o.stop(t + .8); },
};
const sndBtn = document.getElementById("snd");
sndBtn.setAttribute("aria-pressed", String(snd.on));
sndBtn.addEventListener("click", () => { snd.on = !snd.on; localStorage.setItem("pitwall-sound", snd.on ? "on" : "off"); sndBtn.setAttribute("aria-pressed", String(snd.on)); if (snd.on) snd.click(); });
const buzz = (p) => { if (navigator.vibrate) navigator.vibrate(p); };

// ---- key position: the switch's return spring, and the keychain swinging ---------------------------------------------
let keyAngle = 0, keyIdx = 0, shownAngle = 0, keyVel = 0, springing = false, springT = 0;
let p1 = 0, v1 = 0, p2 = 0, v2 = 0, lastA = 0, lastW = 0, lastPx = null, lastPv = 0, lastT = 0, swinging = false;
function drawCharm() {
  const tr = `translate(${r1(hole[0])} ${r1(hole[1])}) rotate(${r1(p1 * 180 / Math.PI)})`;
  ringBack.setAttribute("transform", tr); ringFront.setAttribute("transform", tr);
  const bx = hole[0] - 2 * RING * Math.sin(p1), by = hole[1] + 2 * RING * Math.cos(p1);
  spare.setAttribute("transform", `translate(${r1(bx)} ${r1(by)}) rotate(${r1(p2 * 180 / Math.PI)})`);
}
function physics(t) {                    // the ring swings on the key, the spare key swings on the ring
  const dt = Math.min(.04, (t - (lastT || t)) / 1000) || .016; lastT = t;
  const w = (shownAngle - lastA) / dt, acc = (w - lastW) / dt; lastA = shownAngle; lastW = w;
  if (!reduced) {
    v1 += (-38 * Math.sin(p1) - 2.2 * v1 + (acc / 220) * Math.cos(p1)) * dt; p1 = Math.max(-1, Math.min(1, p1 + v1 * dt));
    const px = -2 * RING * Math.sin(p1), pv = lastPx == null ? 0 : (px - lastPx) / dt, pa = (pv - lastPv) / dt; lastPx = px; lastPv = pv;
    v2 += (-30 * Math.sin(p2) - 1.6 * v2 - (pa / 70) * Math.cos(p2)) * dt; p2 = Math.max(-1.2, Math.min(1.2, p2 + v2 * dt));
  }
  drawCharm();
  if (Math.abs(p1) + Math.abs(v1) + Math.abs(p2) + Math.abs(v2) > .003 || dragging || springing) requestAnimationFrame(physics);
  else { swinging = false; lastT = 0; lastW = 0; lastPx = null; lastPv = 0; }
}
function kick() { if (!swinging) { swinging = true; lastT = 0; lastA = shownAngle; lastW = 0; requestAnimationFrame(physics); } }
function springStep(t) {                 // a damped spring pulls the key to keyAngle: the detent, or START springing back
  const dt = Math.min(.033, (t - (springT || t)) / 1000) || .016; springT = t;
  keyVel += (380 * (keyAngle - shownAngle) - 24 * keyVel) * dt; shownAngle += keyVel * dt;
  if (Math.abs(keyAngle - shownAngle) < .05 && Math.abs(keyVel) < 1) { shownAngle = keyAngle; keyVel = 0; springing = false; springT = 0; }
  drawKey(shownAngle); drawCharm();
  if (springing) requestAnimationFrame(springStep);
}
function setKey(a, spring) {
  keyAngle = a;
  if (spring && !reduced) { if (!springing) { springing = true; springT = 0; requestAnimationFrame(springStep); } }
  else { springing = false; keyVel = 0; shownAngle = a; drawKey(a); drawCharm(); }
  const idx = a >= START_ZONE ? 3 : a >= 45 ? 2 : a >= 15 ? 1 : 0;
  if (idx !== keyIdx) { keyIdx = idx; snd.click(); buzz(8); onPosition(idx); }
  posLabels.forEach((p, i) => p.classList.toggle("here", i === keyIdx));
  body.dataset.key = String(keyIdx);
  ctl.setAttribute("aria-valuenow", String(keyIdx)); ctl.setAttribute("aria-valuetext", NAMES[keyIdx]);
  kick();
}

// ---- engine / PC state machine --------------------------------------------------------------------------------
let engine = "checking", cranking = null, crankTimer = 0, stutter = 0, idleTimer = 0, idleBase = 850, powered = false, timers = [];
const live = () => engine === "running" || engine === "warming" || engine === "firing" || engine === "online";
const later = (fn, ms) => timers.push(setTimeout(fn, ms));
const clearLater = () => { timers.forEach(clearTimeout); timers = []; };
function setState(s, word, say, sub) { engine = s; body.dataset.state = s; lcdWord = word || ""; lcdShow(); if (say != null) sayEl.textContent = say; if (sub != null) subEl.textContent = sub; }
function idle(kind) {
  clearInterval(idleTimer); idleTimer = 0; if (kind === "none") return;
  const spread = kind === "rough" ? 150 : 40;
  const tick = () => setRpm(idleBase + (reduced ? 0 : (Math.random() - .5) * spread), true);
  tick(); if (!reduced) idleTimer = setInterval(tick, kind === "rough" ? 420 : 900);
}
function power(on) {                     // ignition ON / OFF with the engine stopped
  powered = on; clearLater(); backlight(on);
  if (on) {
    setLamp(BULB, true); setG("volt", 12.4); setG("fuel", FUEL, "slow");
    later(() => setLamp(["abs", "tcs", "eps"], false), 2400); later(() => setLamp("srs", false), 3800);   // self-tests pass
    snd.pump();
  } else {
    setLamp(Object.keys(LAMP), false);
    setG("rpm", 0, "drop"); setG("oil", 0, "drop"); setG("volt", 8, "drop"); setG("fuel", 0, "slow"); setG("temp", 0, "slow");
  }
}

function onPosition(idx) {
  if (live()) { if (idx === 3) sayEl.textContent = engine === "running" ? "It's already running" : "It's starting, give it a moment"; return; }
  if (!(engine === "off" || engine === "error")) return;
  lcdLit = idx >= 1;
  if (idx === 3) { if (!powered) power(true); startCrank(); return; }
  if (cranking) stopCrank(true);
  if (idx === 2) {
    if (!powered) { power(true); setState(engine, "", "Now turn it to START and hold", "Keep holding until the engine catches."); }
    else lcdShow();
    return;
  }
  if (powered) power(false);
  setState(engine, "", engine === "error" ? sayEl.textContent : "The PC is off",
    idx === 1 ? "That's ACC. Keep going: past ON to START, and hold it." : "Turn the key to START and hold it for a second.");
}
function startCrank() {
  if (cranking) return;
  setState(engine, "CRANK", "Cranking…", "Hold it in START until it catches.");
  cranking = snd.crank(); buzz([30, 40, 30, 40, 30, 40, 30, 40]);
  let k = 0;                             // the starter drags the voltage down: needle stutters, volts sag, backlight browns out
  stutter = setInterval(() => { setRpm(150 + Math.random() * 240, false); if (k++ % 3 === 0) setG("volt", 9.3 + Math.random() * .9); }, 70);
  cluster.classList.add("crank"); cluster.classList.toggle("shake", !reduced);
  crankTimer = setTimeout(fire, CRANK_MS);
}
function stopCrank(early) {
  clearTimeout(crankTimer); clearInterval(stutter); cluster.classList.remove("shake", "crank");
  if (cranking) { cranking(); cranking = null; }
  if (early) { setG("rpm", 0, "drop"); setG("volt", 12.4); setState(engine, "", "Hold it in START a little longer", "The engine catches after about a second."); }
}
async function fire() {
  stopCrank(false); snd.catch(); buzz([60, 40, 140]);
  setState("firing", "WAKE", "Vroom!", "Sending the wake signal through the media server…");
  setRpm(2400, false); later(() => setRpm(1500, true), 260);
  setG("oil", 5.6); later(() => setG("volt", 14.4), 300);
  if (!reduced) { cluster.classList.add("surge"); later(() => cluster.classList.remove("surge"), 800); }
  later(() => setLamp("oil", false), 180); later(() => setLamp(["bat", "brake"], false), 650);
  later(() => setLamp(["eng", "abs", "tcs", "eps", "srs"], false), 1300);
  let res = null, code = 0;
  try { const r = await fetch("/api/wake", { method: "POST", headers: { "X-Pitwall-Wake": "1" }, cache: "no-store" }); code = r.status; res = await r.json(); }
  catch { res = { ok: false, message: "Couldn't reach pitwall." }; }
  if (res && res.ok && /already on/i.test(res.message || "")) return running("It was already running");
  if ((res && res.ok) || code === 429) return warmUp();
  stall(true, "STALL", "It stalled", (res && res.message ? res.message + " " : "") + "Turn the key back and try again in a minute.");
}
function stall(sound, word, say, sub) {
  clearLater(); idle("none"); if (sound) snd.stall();
  setG("rpm", 0, "drop"); setG("oil", 0, "drop"); setG("volt", 12.2);
  setLamp(CHARGE, true); setLamp("pc", false);
  setState("error", word, say, sub);
}
async function warmUp() {
  setState("warming", "WARM UP", "The PC is starting…", "It takes about a minute. You can close this page.");
  idleBase = 1500; idle("rough");
  for (let i = 0; i < POLL_MAX; i++) {
    await sleep(POLL_MS);
    const t = Math.min(.5, .04 + i * .04), w = (t - .04) / .46;     // coolant warms: fast idle and oil pressure come down
    setG("temp", t, "slow"); setG("oil", 5.6 - 2 * w, "slow"); idleBase = 1500 - 620 * w;
    if ((await pcState()) === "On") { await online(); return; }
  }
  stall(false, "NO START", "It didn't come up", "Nothing after 3 minutes. It may be switched off at the wall. Try once more, or press its power button.");
}
async function online() {
  setState("online", "ONLINE", "Redline is online", "The PC is on. You can close this page.");
  idle("none"); setLamp("pc", true); snd.blip(); buzz([40, 60, 40]);
  setRpm(reduced ? 850 : 4600, true); setG("temp", .5, "slow");
  for (let i = 0; i < 2; i++) {          // two flashes of the hazards: thank you
    setLamp(["left", "right"], true); snd.tick(true); await sleep(340);
    setLamp(["left", "right"], false); snd.tick(false); await sleep(340);
  }
  running();
}
function running(say) {
  clearLater(); idle("none"); powered = true; lcdLit = true; backlight(true);
  setLamp(BULB, false); setLamp(["left", "right"], false); setLamp("pc", true);
  setG("temp", .5, "slow"); setG("oil", 3.4, "slow"); setG("volt", 14.2); setG("fuel", FUEL, "slow");
  setState("running", "", say || "Redline is running", "The PC is on. Nothing to do here.");
  idleBase = 850; idle("smooth");
  if (keyIdx !== 2) setKey(DET[2], true);
}
async function pcState() {
  try { const r = await fetch("/api/workstation", { cache: "no-store" }); return (await r.json()).state || "unknown"; }
  catch { return "unknown"; }
}

// ---- turning the key: drag (touch / mouse), arrow keys, or Enter for the whole sequence --------------------------
let dragging = false, grabA = 0, grabKey = 0;
const center = () => { const r = ign.getBoundingClientRect(), [fx, fy] = P(0, 0, Z_FACE); return [r.left + r.width * fx / VB_W, r.top + r.height * fy / VB_H]; };
const pointerAngle = (e) => {            // undo the bezel's foreshortening so the key follows the finger round the ellipse
  const [cx, cy] = center(), x = (e.clientX - cx) / cb, y = (e.clientY - cy + x * sb * sa) / ca;
  return Math.atan2(x, -y) * 180 / Math.PI;
};
ctl.addEventListener("pointerdown", (e) => {
  if (engine === "checking" || engine === "firing") return;
  e.preventDefault(); ctl.setPointerCapture(e.pointerId); snd.ready();
  springing = false; keyVel = 0; keyAngle = shownAngle; dragging = true; grabA = pointerAngle(e); grabKey = shownAngle; kick();
});
ctl.addEventListener("pointermove", (e) => {
  if (!dragging) return;
  let d = pointerAngle(e) - grabA; if (d > 180) d -= 360; if (d < -180) d += 360;
  let a = Math.max(0, Math.min(DET[3], grabKey + d));
  if (live()) a = Math.min(a, 72);        // no cranking a running engine
  setKey(a, false);
});
function release() {
  if (!dragging) return; dragging = false;
  let target;
  if (keyAngle >= 70) target = DET[2];                                  // START is spring-loaded: back to ON
  else target = DET.slice(0, 3).reduce((b, x) => (Math.abs(x - keyAngle) < Math.abs(b - keyAngle) ? x : b), 0);
  if (live() && target < DET[2]) {
    target = DET[2]; sayEl.textContent = "The PC stays on"; subEl.textContent = "The key can't switch it off from here.";
  }
  setKey(target, true);
}
ctl.addEventListener("pointerup", release); ctl.addEventListener("pointercancel", release);
ctl.addEventListener("contextmenu", (e) => e.preventDefault());
let keyHeld = false;
ctl.addEventListener("keydown", (e) => {
  if (engine === "checking" || engine === "firing") return;
  snd.ready();
  if (e.key === "ArrowRight" || e.key === "ArrowUp") {
    e.preventDefault(); if (e.repeat) return;
    const next = Math.min(3, keyIdx + 1);
    if (next === 3 && live()) return;
    if (next === 3) keyHeld = true;
    setKey(DET[next], true);
  } else if ((e.key === "ArrowLeft" || e.key === "ArrowDown") && !live()) {
    e.preventDefault(); setKey(DET[Math.max(0, keyIdx - 1)], true);
  } else if ((e.key === "Enter" || e.key === " ") && !e.repeat) {
    e.preventDefault(); autoStart();
  } else if (e.key === "Escape" && keyIdx === 3) { setKey(DET[2], true); }
});
ctl.addEventListener("keyup", (e) => { if ((e.key === "ArrowRight" || e.key === "ArrowUp") && keyHeld) { keyHeld = false; if (keyIdx === 3) setKey(DET[2], true); } });
async function autoStart() {                     // keyboard / screen reader: the whole turn in one go
  if (!(engine === "off" || engine === "error")) return;
  setKey(DET[1], true); await sleep(350); setKey(DET[2], true); await sleep(900);
  setKey(DET[3], true); await sleep(CRANK_MS + 250); if (keyIdx === 3) setKey(DET[2], true);
}

// ---- start ----------------------------------------------------------------------------------------------------------
build(); narrow.addEventListener("change", build);
setKey(0, false);
setInterval(lcdShow, 15000);
(async () => {
  setState("checking", "", "Checking the PC…", " ");
  const s = await pcState();
  if (s === "On") { setKey(DET[2], false); return running(); }
  setState(s === "Off" ? "off" : "error", "", s === "Off" ? "The PC is off" : "Can't see the PC right now",
    s === "Off" ? "Turn the key to START and hold it for a second." : "The media server didn't answer. You can still try: turn the key.");
})();
document.addEventListener("visibilitychange", async () => {
  if (document.hidden || !(engine === "off" || engine === "error") || cranking) return;
  if ((await pcState()) === "On") running();
});
