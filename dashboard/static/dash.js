// Pitwall dash: what's going wrong, what will cost money, what runs out early. Data from /api/summary.
// DOM is built with textContent only (strict CSP; nothing from the API is parsed as HTML).
"use strict";

const ICON = { green: "✓", amber: "▲", red: "✕", grey: "?" };
const WORD = { green: "OK", amber: "Heads up", red: "Alert", grey: "No data" };
const $ = (id) => document.getElementById(id);

function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "text") el.textContent = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "style") for (const [sk, sv] of Object.entries(v)) el.style.setProperty(sk, sv);
    else el.setAttribute(k, v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  return el;
}
const svg = (tag, attrs) => { const el = document.createElementNS("http://www.w3.org/2000/svg", tag); for (const [k, v] of Object.entries(attrs || {})) el.setAttribute(k, v); return el; };

// ---- formatting ---------------------------------------------------------------------------------
const usd = (v, digits) => v == null ? "–" : (v > 0 && v < 0.005 ? "<$0.01" : "$" + v.toFixed(digits ?? (v >= 100 ? 0 : 2)));
function bytes(b) {
  if (b == null) return "–";
  const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0, v = b;
  while (v >= 1000 && i < u.length - 1) { v /= 1000; i++; }
  return (v >= 100 || i === 0 ? v.toFixed(0) : v.toFixed(1)) + " " + u[i];
}
const compact = (n) => n == null ? "–" : n >= 1e6 ? (n / 1e6).toFixed(1) + "M" : n >= 1e3 ? Math.round(n / 1e3) + "k" : String(Math.round(n));
const pct = (v) => v == null ? "–" : (v < 1 && v > 0 ? v.toFixed(1) : Math.round(v)) + "%";
const day = (iso) => iso ? new Date(iso).toLocaleDateString("en-ZA", { weekday: "short", day: "numeric", month: "short" }) : "–";
const dayTime = (iso) => iso ? new Date(iso).toLocaleString("en-ZA", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "–";
function ago(sec) {
  if (sec == null) return "never";
  if (sec < 90) return "just now"; if (sec < 5400) return Math.round(sec / 60) + " min ago";
  if (sec < 172800) return Math.round(sec / 3600) + " h ago"; return Math.round(sec / 86400) + " days ago";
}
const worst = (states) => ["red", "amber", "grey", "green"].find((s) => states.includes(s)) || "green";

// ---- provider consoles (every logo and provider name links here) --------------------------------------
const LINKS = {
  exa: ["Exa dashboard", "https://dashboard.exa.ai/usage"],
  keenable: ["Keenable console", "https://app.keenable.ai/console/usage"],
  openrouter: ["OpenRouter activity", "https://openrouter.ai/activity"],
  oracle: ["Oracle Cloud console", "https://cloud.oracle.com/?region=af-johannesburg-1"],
  openwebui: ["Pitwall (Open WebUI)", "https://pitwall.tailbd2723.ts.net"],
  redline: ["Strata on WORKSTATION", "http://workstation.tailbd2723.ts.net:8888"],
  pitwall: ["pitwall in the Oracle console", "https://cloud.oracle.com/compute/instances?region=af-johannesburg-1"],
  mediaserver: ["MEDIASERVER dashboard", "http://mediaserver.tailbd2723.ts.net:3000"],
  tailscale: ["Tailscale admin", "https://login.tailscale.com/admin/machines"],
};
const link = (key, ...kids) => LINKS[key]
  ? h("a", { href: LINKS[key][1], target: "_blank", rel: "noopener noreferrer", class: "plink", title: "Open " + LINKS[key][0] }, ...kids)
  : h("span", {}, ...kids);

// ---- building blocks ------------------------------------------------------------------------------
function logo(name, opts = {}) {
  const cls = "logo" + (opts.sm ? " sm" : "");
  let el;
  if (name === "oracle" || name === "openrouter")
    el = h("span", { class: cls + " mask", "aria-hidden": "true" }, h("i", { style: { "--m": `url(/static/logo-${name}.svg)` } }));
  else {
    const src = { exa: "logo-exa.ico", keenable: "logo-keenable.ico", openwebui: "logo-openwebui.png", redline: "logo-redline.svg",
      pitwall: "icon-192.png" }[name];
    el = h("span", { class: cls + (name === "redline" || name === "pitwall" ? " badge" : ""), "aria-hidden": "true" },
      h("img", { src: "/static/" + src, alt: "" }));
  }
  return opts.nolink ? el : link(opts.link || name, el);
}
function pill(state, label) { return h("span", { class: "pill " + state }, h("span", { "aria-hidden": "true", text: ICON[state] }), label || WORD[state]); }

function meter(g, thin) {
  const used = g && g.pct != null ? Math.min(100, g.pct) : 0;
  const proj = g && g.projected_pct != null ? Math.min(100, Math.max(used, g.projected_pct)) : used;
  const m = h("div", { class: "meter " + (thin ? "thin " : "") + ((g && g.state) || "grey") + (used === 0 ? " zero" : ""),
    role: "meter", "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": String(Math.round(used)),
    "aria-label": g ? `${g.title}: ${pct(g.pct)} used` : "no data" });
  if (proj > used) m.append(h("span", { class: "proj", style: { width: proj + "%" } }));
  m.append(h("span", { class: "used", style: { width: used + "%" } }));
  return m;
}
function spark(values, label, fmt) {
  const n = values.length; if (!n) return null;
  const W = 280, H = 34, gap = 3, bw = (W - gap * (n - 1)) / n, max = Math.max(1, ...values.map((v) => v.v));
  const s = svg("svg", { class: "spark", viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", role: "img", "aria-label": label });
  values.forEach((v, i) => {
    const bh = v.v > 0 ? Math.max(2, (v.v / max) * (H - 2)) : 1.5, x = i * (bw + gap);
    const g = svg("g");
    const t = svg("title"); t.textContent = `${v.d}: ${fmt ? fmt(v.v) : v.v}`; g.append(t);
    g.append(svg("rect", { x, y: H - bh, width: bw, height: bh, rx: 1.5, class: i === n - 1 ? "now" : "" }));
    g.append(svg("rect", { x, y: 0, width: bw + gap, height: H, class: "hit" }));
    s.append(g);
  });
  return s;
}
const sparkCap = (first, last) => h("div", { class: "spark-cap" }, h("span", { text: first }), h("span", { text: last }));
function kv(pairs) { return h("div", { class: "kv" }, pairs.filter(Boolean).flatMap(([k, v]) => [h("span", { text: k }), h("span", { text: v })])); }
function more(label, ...kids) { return h("details", { class: "more" }, h("summary", { text: label || "more" }), ...kids); }
function table(head, rows) {
  return h("table", {}, h("thead", {}, h("tr", {}, head.map((c, i) => h("th", { class: i ? "n" : "", text: c })))),
    h("tbody", {}, rows.map((r) => h("tr", {}, r.map((c, i) => h("td", { class: i ? "n" : "", text: c }))))));
}

// ---- verdict ---------------------------------------------------------------------------------
function verdict(d, gates) {
  const items = alertItems(d.alerts);
  for (let g of Object.values(gates)) {
    if (g.state === "green") continue;
    let msg;
    if (g.state === "grey") msg = `${g.title}: no fresh data${g.age_s ? " (" + ago(g.age_s) + ")" : ""}`;
    else if (g.id === "exa_month" && g.runout_at) { msg = `Exa credit runs out ~${day(g.runout_at)}; Keenable takes over`; g = { ...g, state: "amber" }; }
    else if (g.runout_at) msg = `${g.title}: runs out around ${day(g.runout_at)} at this pace`;
    else if (g.id === "oci_cost") msg = "Oracle has billed something this month";
    else if (g.kind === "stock") msg = `${g.title}: over the free limit`;
    else msg = `${g.title}: ${pct(g.pct)} used${g.projected_pct != null ? ", heading for " + pct(g.projected_pct) : ""}`;
    items.push({ state: g.state, msg });
  }
  for (const [name, s] of Object.entries(d.sources || {}))
    if (s.error && !(name === "engine" && /off/i.test(s.error))) items.push({ state: "grey", msg: `${name} data: ${s.error}` });
  const st = worst(items.filter((i) => !i.quiet).map((i) => i.state));
  const v = $("verdict"); v.dataset.state = st; v.replaceChildren();
  const head = st === "green" ? (items.length ? "Nothing new" : "All clear") : st === "red" ? "Something needs you now"
    : st === "amber" ? `Heads up: ${items.filter((i) => i.state !== "grey").length || items.length} thing${items.length > 1 ? "s" : ""} to watch`
    : "Some data is missing";
  const g = gates;
  v.append(h("div", { class: "mark", "aria-hidden": "true", text: ICON[st] }),
    h("div", {}, h("h1", { text: head }),
      items.length ? h("ul", {}, items.map((i) => h("li", { class: i.state }, h("span", { class: "ic", "aria-hidden": "true", text: ICON[i.state] }), i.msg))) : null),
    h("div", { class: "resets" },
      g.or_week && h("div", {}, "Slipstream + Scramble reset ", h("b", { text: dayTime(g.or_week.resets_at) })),
      g.exa_month && h("div", {}, "Exa credit resets ", h("b", { text: day(g.exa_month.resets_at) })),
      h("div", {}, "Oracle month ends ", h("b", { text: day((g.oci_egress || {}).resets_at || (g.exa_month || {}).resets_at) }))));
}

// ---- running out ------------------------------------------------------------------------------
function sayPace(g, unitFmt, periodWord) {
  if (!g || g.state === "grey") return h("p", { class: "say" }, h("span", { class: "ic", text: "?" }), "No fresh data.");
  if (g.runout_at) return h("p", { class: "say" }, h("span", { class: "ic", text: ICON[g.state] }),
    `Runs out around ${day(g.runout_at)} at this pace (${unitFmt(g.pace_per_day)} a day).`);
  return null;                           // the meter legend already shows the projection
}
function tank({ state, logoName, logos, title, sub, left, of, g, say, legend, extra, facts, sparkEl }) {
  return h("article", { class: "tank", "data-state": state },
    h("div", { class: "hd" }, ...(logos || [logo(logoName)]), h("div", {}, h("div", { class: "t" }, link(logoName, title)), h("div", { class: "s", text: sub })),
      h("span", { class: "st" }, pill(state))),
    h("div", { class: "big" }, h("span", { class: "v", text: left }), h("span", { class: "of", text: of })),
    meter(g), legend, say, extra, sparkEl, facts);
}
function fuel(d, gates) {
  const box = $("fuel"); box.replaceChildren();
  const ex = gates.exa_month, kn = gates.keenable_month, ow = d.usage.owui || {}, rt = d.usage.router || {};
  const dailyExa = (ow.daily || []).map((x) => ({ d: x.date, v: (x.exa || {}).search_web || 0 }));
  const exaOff = rt.exa && rt.exa.off_reason;
  const wsState = worst([ex ? (ex.state === "red" ? "amber" : ex.state) : "grey", kn ? kn.state : "grey"]);
  const search = tank({                 // OpenRouter (Slipstream + Scramble) goes first, web search under it
    state: wsState, logoName: "exa", logos: [logo("exa"), logo("keenable", { sm: true })], title: "Web search",
    sub: "Exa, then Keenable",
    left: ex ? usd(Math.max(0, ex.limit - ex.used)) + " left" : "–", of: ex ? `of ${usd(ex.limit, 0)} this month` : "", g: ex,
    legend: ex && h("div", { class: "legend" }, h("span", {}, h("i"), `used ${usd(ex.used)}`),
      ex.end_value != null && h("span", {}, h("i", { class: "h" }), `projected by ${day(ex.resets_at)}: ${usd(ex.end_value)}`)),
    say: exaOff ? h("p", { class: "say" }, h("span", { class: "ic", text: ICON.amber }), `Exa is off for the rest of the month (${exaOff}). Keenable is answering.`)
      : sayPace(ex, (v) => usd(v), "month"),
    extra: kn && h("div", { class: "sub-meters" }, h("div", { class: "row" }, h("span", { class: "n" }, link("keenable", "Keenable")),
      meter(kn, true), h("span", { class: "f", text: `${(kn.limit - kn.used).toLocaleString("en-ZA")} requests left` }))),
    sparkEl: dailyExa.length ? h("div", {}, spark(dailyExa, "Exa searches per day, last 14 days", (v) => v + " searches"),
      sparkCap("searches per day, 14 days", "")) : null,
    facts: h("div", { class: "facts" },
      h("span", {}, "Today ", h("b", { text: `${(ow.exa_today || {}).search_web ?? "–"} searches · ${(ow.exa_today || {}).fetch_url ?? "–"} pages` })),
      h("span", {}, "Fallbacks this month ", h("b", { text: String(rt.fallbacks ?? "–") })),
      ex && ex.estimate ? h("span", { class: "est", title: "Router not answering: counted from Open WebUI's searches at Exa's prices", text: "estimate" }) : null),
  });
  const wk = gates.or_week, mo = gates.or_month, cr = gates.or_credit, o = d.usage.openrouter || {};
  const st = worst([wk, mo, cr].filter(Boolean).map((g) => g.state));
  const sub = (label, g, fmt) => g && h("div", { class: "row" }, h("span", { class: "n", text: label }), meter(g, true),
    h("span", { class: "f", text: fmt(g) }));
  box.append(tank({
    state: wk ? st : "grey", logoName: "openrouter", title: "Slipstream + Scramble", sub: "OpenRouter",
    left: wk ? usd(Math.max(0, wk.limit - wk.used)) + " left" : "–", of: wk ? `of ${usd(wk.limit)} this week` : "", g: wk,
    legend: wk && h("div", { class: "legend" }, h("span", {}, h("i"), `used ${usd(wk.used)}`),
      wk.end_value != null && h("span", {}, h("i", { class: "h" }), `projected by ${day(wk.resets_at)}: ${usd(wk.end_value)}`)),
    say: sayPace(wk, (v) => usd(v), "week"),
    extra: h("div", { class: "sub-meters" },
      sub("This month", mo, (g) => `${usd(g.used)} of ${usd(g.limit, 0)} target`),
      sub("Credit", cr, (g) => `${usd(g.limit - g.used)} left of ${usd(g.limit, 0)}`)),
    facts: h("div", { class: "facts" },
      h("span", {}, "Today ", h("b", { text: usd(o.today) })),
      (d.usage.images || {}).ok ? h("span", { title: "Muse Image 2 via the image router, $0.01 an image (part of the spend above)" },
        "Images this month ", h("b", { text: `${d.usage.images.month_images} · ${usd(d.usage.images.month_cost)}` })) : null,
      h("span", {}, "Resets ", h("b", { text: wk ? dayTime(wk.resets_at) : "–" }))),
  }));
  box.append(search);
}

// ---- Oracle guardrails --------------------------------------------------------------------------
function oracle(d, gates) {
  const p = $("oracle"); p.replaceChildren();
  const ids = ["oci_egress", "oci_block", "oci_a1", "oci_micro", "oci_backups", "oci_objects", "oci_obj_req", "oci_monitoring", "oci_vpu"];
  const rails = ids.map((id) => gates[id]).filter(Boolean);
  const cost = gates.oci_cost;
  const ok = rails.filter((g) => g.state === "green").length;
  const order = { red: 0, amber: 1, grey: 2, green: 3 };
  rails.sort((a, b) => order[a.state] - order[b.state] || ids.indexOf(a.id) - ids.indexOf(b.id));
  const vm = (d.usage.oracle || {}).vnic || {};
  const figure = {
    oci_egress: (g) => [h("b", { text: bytes(g.used) }), ` of ${bytes(g.limit)}`],
    oci_block: (g) => [h("b", { text: `${g.used} GB` }), ` of ${g.limit} GB`],
    oci_a1: (g) => [h("b", { text: `${g.used} of ${g.limit}` }), " OCPU"],
    oci_micro: (g) => [h("b", { text: `${g.used} of ${g.limit}` }), " VMs"],
    oci_backups: (g) => [h("b", { text: `${g.used} of ${g.limit}` })],
    oci_objects: (g) => [h("b", { text: bytes(g.used) }), ` of ${bytes(g.limit)}`],
    oci_obj_req: (g) => [h("b", { text: compact(g.used) }), ` of ${compact(g.limit)}`],
    oci_monitoring: (g) => [h("b", { text: `${g.used} M` }), ` of ${compact(g.limit)} M`],
  };
  const smalls = {
    oci_egress: (g) => [g.end_value != null ? `~${bytes(g.end_value)} by month end` : null, ...Object.entries(vm).map(([k, v]) => `${k} ${bytes(v.out_month)}`)].filter(Boolean).join(" · ") || null,
    oci_a1: (g) => (g.detail || "").split("|")[0].trim() || null,
  };
  p.append(h("div", { class: "hd" }, logo("oracle"),
    h("div", {}, h("div", { class: "t" }, link("oracle", "Oracle Cloud"))),
    h("div", { class: "sum" },
      cost ? pill(cost.state, cost.used == null ? "Billed: no data" : `${cost.unit} ${cost.used.toFixed(2)} billed`) : null,
      pill(ok === rails.length ? "green" : worst(rails.map((g) => g.state)), `${ok}/${rails.length} within free`))));
  const list = h("div", { class: "rails" });
  for (const g of rails) {
    const quiet = g.state === "green";
    const row = h("div", { class: `rail ${g.state}${quiet ? " quiet" : ""}`, role: "button", tabindex: "0", title: g.text,
      onclick: () => row.classList.toggle("open"), onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); row.classList.toggle("open"); } } },
      h("span", { class: "ic", "aria-label": WORD[g.state], text: ICON[g.state] }),
      h("span", { class: "n" }, g.title, smalls[g.id] && smalls[g.id](g) ? h("small", { text: smalls[g.id](g) }) : null),
      g.id === "oci_vpu" ? h("span", { class: "check bar", text: g.used === 0 ? "all on Balanced" : `${g.used} above Balanced` })
        : h("span", { class: "bar" }, meter(g, true)),
      h("span", { class: "f" }, ...(figure[g.id] ? figure[g.id](g) : [""])),
      h("span", { class: "why", text: g.text + (g.detail ? "  " + g.detail : "") }));
    list.append(row);
  }
  p.append(list);
}

// ---- systems -----------------------------------------------------------------------------------
function systems(d) {
  const box = $("systems"); box.replaceChildren();
  const now = Date.now() / 1000, src = d.sources || {}, u = d.usage || {};
  const CHIPLINK = { "MEDIASERVER": "mediaserver", "Redline": "redline", "pitwall": "pitwall", "Oracle VMs": "oracle" };
  const chip = (state, logoName, t, s) => h("div", { class: "chip " + state }, logoName ? logo(logoName, { sm: true }) : null,
    h("div", { class: "tx" }, h("div", { class: "t" }, CHIPLINK[t] ? link(CHIPLINK[t], t) : t), h("div", { class: "s", text: s })),
    h("span", { class: "ic", "aria-label": WORD[state], text: ICON[state] }));
  const bad = Object.entries(src).filter(([n, s]) => s.error && !(n === "engine" && /off/i.test(s.error)));
  box.append(chip(bad.length ? "amber" : "green", null, "Data feeds",
    bad.length ? bad.map(([n]) => n).join(", ") + " failing" : `${Object.keys(src).length} live`));
  const ws = (u.workstation || {}).state, e = u.engine || {};
  box.append(chip(ws === "On" ? (src.engine && src.engine.error ? "amber" : "green") : ws === "Off" ? "green" : "grey", "redline",
    "Redline", ws === "On" ? `On · ${(e.loaded || []).length ? "model loaded" : "no model loaded"} · idle ${e.idle_min ?? "?"} min` : ws === "Off" ? "Off" : "state unknown"));
  const rt = u.router || {};
  box.append(chip(!rt.ok ? "red" : rt.exa && rt.exa.off_reason ? "amber" : "green", null, "Search router",
    !rt.ok ? ((src.router || {}).error || "not answering") : rt.exa && rt.exa.off_reason ? "Keenable (Exa off)" : `Exa · ${rt.fallbacks || 0} fallbacks`));
  const im = u.images || {};
  box.append(chip(!im.ok ? "red" : im.daily_limit && im.day_images >= 0.8 * im.daily_limit ? "amber" : "green", null, "Image router",
    !im.ok ? ((src.images || {}).error || "not answering")
      : `${im.day_images} today${im.daily_limit ? ` of ${im.daily_limit}` : ""} · Muse Image 2`));
  box.append(chip(src.workstation && src.workstation.error ? "red" : "green", null, "MEDIASERVER",
    src.workstation && src.workstation.error ? "can't reach Shakedown" : "reachable"));
  const host = u.host || {};
  if (host.mem_total) {
    const cpu = host.cpu_pct, mem = 100 * host.mem_used / host.mem_total, disk = 100 * host.disk_used / host.disk_total;
    const st = cpu > 90 || mem > 90 || disk > 90 ? "red" : cpu > 75 || mem > 80 || disk > 80 ? "amber" : "green";
    box.append(chip(st, "pitwall", "pitwall", `CPU ${pct(cpu)} · RAM ${pct(mem)} · disk ${pct(disk)}`));
  }
  const inst = (u.oracle || {}).instances || [];
  if (inst.length) {
    const down = inst.filter((i) => i.state !== "RUNNING");
    box.append(chip(down.length ? "red" : "green", "oracle", "Oracle VMs",
      down.length ? down.map((i) => `${i.name} ${i.state.toLowerCase()}`).join(", ") : `${inst.length} running · ${inst.map((i) => i.name).join(", ")}`));
  }
}

// ---- usage (quiet) -----------------------------------------------------------------------------
function usage(d, gates) {
  const box = $("usage"); box.replaceChildren();
  const u = d.usage || {};
  const card = (logoName, title, side, headV, headL, mini, sp, moreEl) => h("article", { class: "uc" },
    h("div", { class: "hd" }, logo(logoName, { sm: true }), h("span", { class: "t" }, link(logoName, title)), side && h("span", { class: "s", text: side })),
    h("div", { class: "head" }, h("span", { class: "v", text: headV }), h("span", { class: "l", text: headL })),
    mini && h("div", { class: "mini" }, mini), sp, moreEl);
  const b = (label, val) => h("span", {}, label + " ", h("b", { text: val }));

  const ow = u.owui || {}, daily = ow.daily || [], today = daily.at(-1) || {};
  const models = Object.entries(ow.models_month || {}).sort((a, b) => b[1].replies - a[1].replies);
  box.append(card("openwebui", "Pitwall chats", null, String(today.messages ?? "–"), "messages today",
    [b("chats today", String(today.chats ?? "–")), b("active (7 d)", `${ow.active_users_7d ?? "–"} of ${ow.users ?? "–"}`), b("all chats", String(ow.chats_total ?? "–"))],
    daily.length ? h("div", {}, spark(daily.map((x) => ({ d: x.date, v: x.messages })), "Your messages per day, 14 days"), sparkCap("messages per day, 14 days", "")) : null,
    more("models this month", table(["Model", "Replies", "Cost"], models.map(([m, v]) => [m.split("/").pop(), String(v.replies), v.cloud ? usd(v.cost, 3) : "local"])),
      h("div", { class: "muted", text: ow.note || "" }))));

  const o = u.openrouter || {};
  const cloud = models.filter(([, v]) => v.cloud);
  // OpenRouter spend: this budget week per model (OpenRouter's own figures for finished UTC days; today's part is
  // itemised once its UTC day ends, 02:00 here), the week's total against the $2.50 budget, and all-time spend.
  const OR_NAMES = [["meta/muse-ember", "Slipstream · Ember"], ["google/gemini-4-neon", "Scramble · Neon"],
    ["deepseek/", "Slipstream fallback · DeepSeek"], ["qwen/", "Slipstream fallback · Qwen4"], ["meta/muse-image", "Images · Muse Image"]];
  const orName = (m) => (OR_NAMES.find(([p]) => m.startsWith(p)) || [null, m.split("/").pop()])[1];
  const wkb = o.week_budget || {};
  const wkSpent = wkb.spent ?? o.week;
  const wkRows = Object.entries(o.week_by_model || {}).sort((a, c) => (c[1].usd || 0) - (a[1].usd || 0));
  const rest = wkSpent != null ? wkSpent - wkRows.reduce((s, [, v]) => s + (v.usd || 0), 0) : null;
  const weekTable = h("div", {},
    h("div", { class: "muted", text: "This week by model" + (o.week_start ? `, since ${day(o.week_start + "T00:00:00Z")}` : "") }),
    table(["Model", "Requests", "Cost"], [
      ...wkRows.map(([m, v]) => [orName(m), String(v.requests ?? "–"), usd(v.usd, 3)]),
      ...(rest != null && rest >= 0.0005 ? [["Today so far (split by model after 02:00)", "", usd(rest, 3)]] : []),
      ["Total this week", "", usd(wkSpent, 2)]]));
  box.append(card("openrouter", "OpenRouter", "all models", usd(wkSpent), wkb.limit != null ? `spent this week, of ${usd(wkb.limit)}` : "spent this week",
    [b("today", usd(o.today)), b("month", usd(o.month)), b("all time", o.credit ? usd(o.credit.used) : "–"), b("credit left", o.credit ? usd(o.credit.left) : "–")],
    weekTable,
    more("this month by model", Object.keys(o.by_model || {}).length
      ? table(["Model", "Requests", "Cost"], Object.entries(o.by_model).sort((a, c) => (c[1].usd || 0) - (a[1].usd || 0)).map(([m, v]) => [orName(m), String(v.requests ?? "–"), usd(v.usd ?? v.usage ?? v.cost, 3)]))
      : table(["Model (from chats)", "Replies", "Cost"], cloud.map(([m, v]) => [orName(m), String(v.replies), usd(v.cost, 3)])),
      kv([["Key cap left", o.key_cap ? usd(o.key_cap.left) + " of " + usd(o.key_cap.limit, 0) : "–"]]))));

  const vn = (u.oracle || {}).vnic || {}, vmm = (u.oracle || {}).vm || {}, relay = vn["plex-relay"] || {};
  const total = Object.values(vn).reduce((a, v) => a + (v.out_month || 0), 0);
  const avg = (arr) => arr && arr.length ? arr.reduce((a, x) => a + x[1], 0) / arr.length : null;
  box.append(card("oracle", "Oracle VMs", null, bytes(total), "sent this month",
    Object.entries(vmm).map(([k, v]) => b(k, `CPU ${pct(avg(v.cpu_pct))} · RAM ${pct(avg(v.mem_pct))}`)),
    relay.out_daily ? h("div", {}, spark(relay.out_daily.map(([dd, v]) => ({ d: dd, v })), "Relay data sent per day", bytes), sparkCap("relay sent per day", "")) : null,
    more("billed quantities", table(["Item", "Amount"], ((u.oracle || {}).quantities || []).map((q) => [q.sku, `${(+q.qty).toFixed(1)} ${q.unit}`])))));

  const host = u.host || {};
  if (host.mem_total) box.append(card("pitwall", "pitwall host", null, pct(host.cpu_pct), "CPU now",
    [b("RAM", `${bytes(host.mem_used)} of ${bytes(host.mem_total)}`), b("disk", `${bytes(host.disk_used)} of ${bytes(host.disk_total)}`)], null,
    more("host details", kv([["Load (1/5/15)", (host.load || []).join(" / ")], ["Containers", `${host.containers} using ${bytes(host.containers_mem)}`],
      ["Up", host.uptime_s ? (host.uptime_s / 3600).toFixed(1) + " h" : "–"],
      ...Object.entries(host.net || {}).map(([k, v]) => [k + " in / out", `${bytes(v.rx_per_s)}/s / ${bytes(v.tx_per_s)}/s`])]))));
}

// ---- Redline engine (Strata on WORKSTATION): live status + history ---------------------------------------------
// Engine numbers (every client: Pitwall, Pi) are Strata's running totals, tallied per day by the dashboard every
// minute; replies, tool calls and failures come from Pitwall's own database. Charts: one axis per chart, thin marks,
// a legend for two series, a tooltip on hover and on keyboard focus (arrow keys), and a table view with every number.
const RL = { range: 30, data: null };
try { const r = Number(localStorage.getItem("pitwall-rl-range")); if ([7, 30, 90].includes(r)) RL.range = r; } catch { /* storage off */ }
const NF = new Intl.NumberFormat("en-ZA");
const nf = (v) => v == null || !isFinite(v) ? "–" : NF.format(Math.round(v));
const isoDay = (iso) => new Date(iso + "T12:00:00");
const shortDay = (iso) => isoDay(iso).toLocaleDateString("en-ZA", { day: "numeric", month: "short" });
const longDay = (iso) => isoDay(iso).toLocaleDateString("en-ZA", { weekday: "short", day: "numeric", month: "short" });
const tps = (v) => v == null ? "–" : nf(v) + " tok/s";
function niceScale(max, n = 3) {
  const m0 = Math.max(max, 1), raw = m0 / n, p = 10 ** Math.floor(Math.log10(raw)), f = raw / p;
  const step = (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * p;
  const top = Math.max(step, Math.ceil(m0 / step) * step), ticks = [];
  for (let v = 0; v <= top + step / 1e6; v += step) ticks.push(v);
  return { top, ticks };
}
const tickFmt = (top) => (v) => top < 10000 ? nf(v) : v >= 1e6 ? +(v / 1e6).toFixed(1) + "M" : v >= 1e3 ? +(v / 1e3).toFixed(1) + "K" : String(v);
function colPath(x, y, w, hgt, r) {   // a column: square at the baseline, rounded data end
  r = Math.min(r, w / 2, hgt);
  if (r <= 0) return `M${x},${y + hgt}V${y}H${x + w}V${y + hgt}Z`;
  return `M${x},${y + hgt}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + hgt}Z`;
}
function svgText(s, x, y, text, cls, anchor) { const t = svg("text", { x, y, class: cls, "text-anchor": anchor || "start" }); t.textContent = text; s.append(t); return t; }

// one tooltip per section; rows = [key class | null, value, label]
function tipShow(tip, box, s, x, title, rows) {
  tip.replaceChildren(h("div", { class: "tt", text: title }),
    ...rows.map(([key, val, lab]) => h("div", { class: "tr" }, key ? h("i", { class: "k " + key, "aria-hidden": "true" }) : h("i", { class: "k none" }),
      h("b", { text: val }), h("span", { text: lab }))));
  tip.classList.add("on");
  const br = box.getBoundingClientRect(), sr = s.getBoundingClientRect(), tw = tip.offsetWidth, at = sr.left - br.left + x;
  tip.style.setProperty("left", Math.max(4, at + 16 + tw > br.width ? at - 16 - tw : at + 16) + "px");
  tip.style.setProperty("top", (sr.top - br.top + 6) + "px");
}
function tipHide(tip) { tip.classList.remove("on"); }
// hover snaps to the nearest day; the chart is one tab stop and the arrow keys move through the days
function hover(s, n, xAt, onShow, onHide) {
  let cur = -1;
  const nearest = (cx) => { const x = cx - s.getBoundingClientRect().left; let b = 0, bd = Infinity;
    for (let i = 0; i < n; i++) { const dd = Math.abs(xAt(i) - x); if (dd < bd) { bd = dd; b = i; } } return b; };
  s.setAttribute("tabindex", "0");
  s.addEventListener("pointermove", (ev) => { cur = nearest(ev.clientX); onShow(cur); });
  s.addEventListener("pointerleave", () => { if (document.activeElement !== s) onHide(); });
  s.addEventListener("focus", () => { if (cur < 0) cur = n - 1; onShow(cur); });
  s.addEventListener("blur", onHide);
  s.addEventListener("keydown", (ev) => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(ev.key)) return;
    ev.preventDefault();
    cur = ev.key === "Home" ? 0 : ev.key === "End" ? n - 1
      : Math.max(0, Math.min(n - 1, (cur < 0 ? n - 1 : cur) + (ev.key === "ArrowLeft" ? -1 : 1)));
    onShow(cur);
  });
}
function xLabels(s, n, xAt, rows, y) {
  const idx = n > 2 ? [0, Math.floor((n - 1) / 2), n - 1] : [...Array(n).keys()];
  idx.forEach((i, k) => svgText(s, xAt(i), y, shortDay(rows[i].date), "ax", n > 2 ? (k === 0 ? "start" : k === 2 ? "end" : "middle") : "middle"));
}

function tokensChart(rows, W, tip, box) {
  const H = 196, m = { l: 48, r: 6, t: 12, b: 24 }, pw = W - m.l - m.r, ph = H - m.t - m.b, n = rows.length;
  const slot = pw / n, bw = Math.max(2, Math.min(24, slot - 2));          // <= 24px, a 2px surface gap between columns
  const { top, ticks } = niceScale(Math.max(0, ...rows.map((r) => r.fresh + r.reused)));
  const fmt = tickFmt(top), y = (v) => m.t + ph - (v / top) * ph, cx = (i) => m.l + slot * i + slot / 2;
  const s = svg("svg", { class: "rl-svg", width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img",
    "aria-label": `Tokens per day for the last ${n} days, new and from the cache. Arrow keys read each day; the table below has every number.` });
  for (const v of ticks) {
    s.append(svg("line", { x1: m.l, x2: W - m.r, y1: y(v), y2: y(v), class: v ? "grid" : "base" }));
    svgText(s, m.l - 8, y(v) + 4, fmt(v), "ax", "end");
  }
  const hlw = Math.min(slot, bw + 8), hl = svg("rect", { class: "hl", x: -999, y: m.t, width: hlw, height: ph, rx: 4 });
  s.append(hl);
  const base = m.t + ph;
  rows.forEach((r, i) => {
    const x = cx(i) - bw / 2, hf = r.fresh > 0 ? Math.max(1.5, (r.fresh / top) * ph) : 0;
    const hr = r.reused > 0 ? Math.max(1.5, (r.reused / top) * ph) : 0, gap = hf && hr ? 2 : 0;
    if (hf) s.append(svg("path", { class: "c-new", d: colPath(x, base - hf, bw, hf, hr ? 0 : 4) }));
    if (hr) s.append(svg("path", { class: "c-cached", d: colPath(x, base - hf - hr, bw, Math.max(1, hr - gap), 4) }));
  });
  xLabels(s, n, cx, rows, H - 6);
  hover(s, n, cx, (i) => {
    const r = rows[i];
    hl.setAttribute("x", cx(i) - hlw / 2);
    tipShow(tip, box, s, cx(i), longDay(r.date), [[null, nf(r.fresh + r.reused), "tokens"], ["c-new", nf(r.fresh), `new: read ${nf(r.read)}, written ${nf(r.out)}`],
      ["c-cached", nf(r.reused), "from the cache"], [null, nf(r.requests), "requests"]]);
  }, () => { hl.setAttribute("x", -999); tipHide(tip); });
  return s;
}

function lineChart(rows, key, W, tip, box, label) {
  const H = 156, m = { l: 48, r: 14, t: 22, b: 24 }, pw = W - m.l - m.r, ph = H - m.t - m.b, n = rows.length;
  const vals = rows.map((r) => r[key]), present = vals.filter((v) => v != null);
  const { top, ticks } = niceScale(present.length ? Math.max(...present) * 1.08 : 1);
  const x = (i) => n === 1 ? m.l + pw / 2 : m.l + (i / (n - 1)) * pw, y = (v) => m.t + ph - (v / top) * ph;
  const s = svg("svg", { class: "rl-svg", width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img",
    "aria-label": `${label} per day for the last ${n} days. Arrow keys read each day; the table below has every number.` });
  for (const v of ticks) {
    s.append(svg("line", { x1: m.l, x2: W - m.r, y1: y(v), y2: y(v), class: v ? "grid" : "base" }));
    svgText(s, m.l - 8, y(v) + 4, nf(v), "ax", "end");
  }
  let d = "", pen = false;
  vals.forEach((v, i) => { if (v == null) { pen = false; return; } d += (pen ? "L" : "M") + x(i).toFixed(1) + "," + y(v).toFixed(1); pen = true; });
  const xh = svg("line", { class: "xh", x1: -999, x2: -999, y1: m.t, y2: m.t + ph });
  s.append(xh);
  if (d) s.append(svg("path", { class: "ln", d }));
  vals.forEach((v, i) => {   // a day with no neighbours would draw nothing as a line: give it a dot
    if (v != null && (i === 0 || vals[i - 1] == null) && (i === n - 1 || vals[i + 1] == null))
      s.append(svg("circle", { class: "pt", cx: x(i), cy: y(v), r: 3.5 }));
  });
  const last = vals.reduce((a, v, i) => v != null ? i : a, -1);
  if (last >= 0) {
    s.append(svg("circle", { class: "dot", cx: x(last), cy: y(vals[last]), r: 4.5 }));
    svgText(s, Math.max(m.l + 40, x(last) - 8), y(vals[last]) - 10, nf(vals[last]) + " tok/s", "lbl", "end");
  }
  const hd = svg("circle", { class: "dot", cx: -999, cy: -999, r: 4.5 });
  s.append(hd);
  xLabels(s, n, x, rows, H - 6);
  hover(s, n, x, (i) => {
    xh.setAttribute("x1", x(i)); xh.setAttribute("x2", x(i));
    if (vals[i] != null) { hd.setAttribute("cx", x(i)); hd.setAttribute("cy", y(vals[i])); } else hd.setAttribute("cx", -999);
    tipShow(tip, box, s, x(i), longDay(rows[i].date), [["ln", vals[i] == null ? "no use" : nf(vals[i]) + " tok/s", label.toLowerCase()]]);
  }, () => { xh.setAttribute("x1", -999); xh.setAttribute("x2", -999); hd.setAttribute("cx", -999); tipHide(tip); });
  return s;
}

function redline(d) {
  RL.data = d;
  const box = $("redline"); box.replaceChildren();
  const u = d.usage || {}, rl = u.redline || {}, e = u.engine || {}, ws = (u.workstation || {}).state;
  const N = [7, 30, 90].includes(RL.range) ? RL.range : 30;
  const eng = (rl.engine_days || []).slice(-N), chat = ((rl.chats || {}).days || []).slice(-N);
  const tip = h("div", { class: "rl-tip", role: "status", "aria-live": "polite" });

  // status line
  const eErr = ((d.sources || {}).engine || {}).error;
  let st = "grey", msg = "State unknown";
  if (ws === "Off") msg = "WORKSTATION is off";
  else if (ws === "On" && eErr && !/off/i.test(eErr)) { st = "amber"; msg = "Engine not answering"; }
  else if ((e.loaded || []).length) { st = "green"; msg = e.status === "busy" ? "Working" : "Loaded"; }
  else if (ws === "On") msg = "Unloaded: loads on the next message";
  const facts = [
    (e.loaded || []).length && e.idle_min != null ? `idle ${e.idle_min} min` : null,
    e.context ? `${nf(e.context)}-token context` : null,
    e.gpu_used_mib ? `graphics memory ${(e.gpu_used_mib / 1024).toFixed(1)} of ${(e.gpu_total_mib / 1024).toFixed(0)} GB` : null,
    e.gpu_temp_c != null ? `${Math.round(e.gpu_temp_c)}°C` : null, e.engine || null].filter(Boolean);
  box.append(h("div", { class: "rl-head" }, logo("redline"),
    h("div", { class: "t" }, link("redline", "Redline · Qwen4 35B"), h("small", { text: " on Strata, WORKSTATION" })),
    pill(st, msg), h("span", { class: "facts", text: facts.join(" · ") })));

  // period: one row above everything it scopes
  box.append(h("div", { class: "rl-range", role: "group", "aria-label": "Period" }, ...[7, 30, 90].map((n) =>
    h("button", { type: "button", class: n === N ? "on" : null, "aria-pressed": String(n === N), text: `${n} days`,
      onclick: () => { RL.range = n; try { localStorage.setItem("pitwall-rl-range", String(n)); } catch { /* storage off */ } redline(RL.data); } }))));

  // per-day values
  const rows = eng.map((r) => {
    const read = Math.max(0, r.prompt_tokens - r.reused);
    return { date: r.date, read, out: r.output_tokens, reused: r.reused, fresh: read + r.output_tokens, requests: r.requests,
      write: r.output_tokens >= 100 && r.decode_ms ? r.output_tokens / (r.decode_ms / 1000) : null,
      readTps: read >= 1000 && r.prompt_ms ? read / (r.prompt_ms / 1000) : null };
  });
  const sum = (arr, f) => arr.reduce((a, r) => a + (r[f] || 0), 0);
  const prompt = sum(eng, "prompt_tokens"), reused = sum(eng, "reused"), out = sum(eng, "output_tokens");
  const readTok = Math.max(0, prompt - reused), dms = sum(eng, "decode_ms"), pms = sum(eng, "prompt_ms");
  const today = rows.at(-1) || {};
  const failN = sum(chat, "tool_failed") + sum(chat, "reply_errors") + sum(chat, "cut_off") + sum(chat, "unfinished");
  const replies = sum(chat, "replies"), timed = sum(chat, "timed");
  const kpi = (label, value, sub, state) => h("div", { class: "rl-kpi" + (state ? " " + state : "") },
    h("div", { class: "l", text: label }), h("div", { class: "v" }, state ? h("span", { class: "ic", "aria-hidden": "true", text: ICON[state] + " " }) : null, value),
    sub ? h("div", { class: "s", text: sub }) : null);
  box.append(h("div", { class: "rl-kpis" },
    kpi("Tokens", compact(prompt + out), `today ${compact((today.fresh || 0) + (today.reused || 0))}`),
    kpi("Writing speed", dms ? nf(out / (dms / 1000)) + " tok/s" : "–", today.write ? `today ${tps(today.write)}` : "average while writing"),
    kpi("Reading speed", pms && readTok ? nf(readTok / (pms / 1000)) + " tok/s" : "–", "new prompt text"),
    kpi("From the cache", prompt ? pct(100 * reused / prompt) : "–", "of prompt tokens"),
    kpi("Replies", nf(replies), `${nf(sum(chat, "tool_calls"))} tool calls${timed ? ` · avg ${(sum(chat, "reply_s") / timed).toFixed(0)} s` : ""}`),
    kpi("Failures", nf(failN), failN ? "see the list below" : "none in this period", failN ? "amber" : "green")));

  // charts
  const grid = h("div", { class: "rl-grid" });
  box.append(grid, tip);
  const card = (cls, title, sub, ...kids) => {
    const plot = h("div", { class: "plot" });
    const c = h("div", { class: "rl-card " + cls }, h("h3", {}, title, sub ? h("span", { class: "muted", text: " " + sub }) : null), ...kids, plot);
    c.plot = plot;
    return c;
  };
  const hasEng = rows.some((r) => r.requests);
  const empty = (txt) => h("p", { class: "rl-empty", text: txt });
  const since = rl.tracking_since ? `Recording since ${shortDay(rl.tracking_since)}.` : "Recording starts with the first request.";
  const tokCard = card("wide", "Tokens per day", "· every client (Pitwall, Pi)",
    h("div", { class: "rl-legend" }, h("span", {}, h("i", { class: "c-new" }), "New (read + written)"), h("span", {}, h("i", { class: "c-cached" }), "From the cache")));
  const wCard = card("", "Writing speed", "· tokens per second");
  const rCard = card("", "Reading speed", "· new prompt tokens per second");
  grid.append(tokCard, wCard, rCard);
  const width = (c) => Math.max(240, c.plot.clientWidth);
  if (hasEng) {
    tokCard.plot.append(tokensChart(rows, width(tokCard), tip, box));
    wCard.plot.append(lineChart(rows.map((r) => ({ date: r.date, v: r.write })), "v", width(wCard), tip, box, "Writing speed"));
    rCard.plot.append(lineChart(rows.map((r) => ({ date: r.date, v: r.readTps })), "v", width(rCard), tip, box, "Reading speed"));
  } else for (const c of [tokCard, wCard, rCard]) c.plot.append(empty("No engine numbers in this period. " + since));

  // tool calls (ranked) and failures
  const counts = {};
  const keys = new Set(chat.map((r) => r.date));
  for (const [day, tools] of Object.entries((rl.chats || {}).tools || {})) {
    if (!keys.has(day)) continue;
    for (const [name, [c, f]] of Object.entries(tools)) { const t = counts[name] || (counts[name] = { name, calls: 0, failed: 0 }); t.calls += c; t.failed += f; }
  }
  let tools = Object.values(counts).sort((a, b) => b.calls - a.calls || a.name.localeCompare(b.name));
  if (tools.length > 8) {
    const rest = tools.slice(7);
    tools = [...tools.slice(0, 7), { name: `Other (${rest.length})`, calls: sum(rest, "calls"), failed: sum(rest, "failed") }];
  }
  const maxC = Math.max(1, ...tools.map((t) => t.calls));
  const tCard = card("", "Tool calls", "· Pitwall chats");
  tCard.plot.append(tools.length ? h("div", { class: "rl-bars", role: "list" }, tools.map((t) => h("div", { class: "rl-bar", role: "listitem" },
    h("span", { class: "n", text: t.name }), h("span", { class: "b" }, h("i", { style: { width: Math.max(1.5, 100 * t.calls / maxC) + "%" } })),
    h("span", { class: "v" }, h("b", { text: nf(t.calls) }), t.failed ? h("span", { class: "f" }, h("span", { "aria-hidden": "true", text: " ▲ " }), `${t.failed} failed`) : null))))
    : empty("No tool calls in this period."));
  const cutoff = Date.now() / 1000 - N * 86400;
  const fails = (((rl.chats || {}).failures) || []).filter((f) => f.at >= cutoff);
  const kinds = {};
  for (const f of fails) kinds[f.kind] = (kinds[f.kind] || 0) + 1;
  const fCard = card("", "Failures", "· Pitwall chats");
  fCard.plot.append(fails.length
    ? h("div", {}, h("div", { class: "rl-kinds" }, Object.entries(kinds).map(([k, c]) => h("span", {}, h("b", { text: String(c) }), " " + k))),
      h("ul", { class: "rl-fail" }, fails.slice(0, 8).map((f) => h("li", {}, h("span", { class: "ic", "aria-hidden": "true", text: "▲" }),
        h("span", { text: f.kind + (f.tool ? ": " + f.tool : "") }), h("span", { class: "muted", text: dayTime(new Date(f.at * 1000).toISOString()) })))))
    : h("p", { class: "rl-ok" }, h("span", { class: "ic", "aria-hidden": "true", text: "✓" }), " No failed tool calls, errors or cut-off replies in this period."));
  const comp = sum(chat, "compactions"), loads = sum(eng, "loads");
  fCard.plot.append(h("p", { class: "muted rl-note", text: `${comp} compaction${comp === 1 ? "" : "s"} (long chats summarised) · ${loads} model load${loads === 1 ? "" : "s"}` }));
  grid.append(tCard, fCard);

  // table view: every number in the charts, newest day first
  const byDay = Object.fromEntries(chat.map((r) => [r.date, r]));
  const trows = rows.filter((r) => r.requests || (byDay[r.date] || {}).replies).reverse().map((r) => {
    const c = byDay[r.date] || {};
    return [longDay(r.date), nf(r.fresh + r.reused), nf(r.read), nf(r.reused), nf(r.out), nf(r.requests), r.write ? nf(r.write) : "–",
      r.readTps ? nf(r.readTps) : "–", nf(c.replies || 0), nf(c.tool_calls || 0),
      nf((c.tool_failed || 0) + (c.reply_errors || 0) + (c.cut_off || 0) + (c.unfinished || 0)), nf(c.compactions || 0)];
  });
  box.append(more("Show as a table",
    trows.length ? h("div", { class: "rl-table" }, table(["Day", "Tokens", "Read", "From cache", "Written", "Requests", "Writing tok/s",
      "Reading tok/s", "Replies", "Tool calls", "Failures", "Compactions"], trows)) : empty("No activity in this period."),
    h("p", { class: "muted rl-note", text: `${since} Tokens and speeds count every client of the engine; replies, tool calls and failures count Pitwall chats.` })));
}
let rlResize = 0;
window.addEventListener("resize", () => { clearTimeout(rlResize); rlResize = setTimeout(() => { if (RL.data) redline(RL.data); }, 200); });

// ---- footer, workstation chip, load ------------------------------------------------------------------
function footer(d) {
  const now = Date.now() / 1000, f = $("sources");
  f.replaceChildren(
    h("div", { class: "consoles" }, h("span", { class: "muted", text: "Consoles: " }),
      ...Object.keys(LINKS).flatMap((k, i) => [i ? " · " : "", link(k, LINKS[k][0])])),
    h("div", { text: "Data: " + Object.entries(d.sources || {}).map(([n, s]) => `${n} ${s.at ? ago(now - s.at) : "never"}${s.refreshing ? " (refreshing)" : ""}`).join(" · ") }));
}
async function wsChip() {
  try {
    const r = await fetch("/api/workstation", { cache: "no-store" }); const j = await r.json();
    $("ws").dataset.state = j.state || "unknown"; $("ws-state").textContent = j.state === "On" ? "online" : j.state === "Off" ? "off" : "?";
  } catch { $("ws-state").textContent = "?"; }
}
let busy = false, shown = null;          // shown: what the headline was made from (alerts.js refreshes its part)
async function load(refresh) {
  if (busy) return; busy = true;
  try {
    const r = await fetch("/api/summary" + (refresh ? "?refresh=oracle" : ""), { cache: "no-store" });
    const d = await r.json();
    const gates = Object.fromEntries((d.gates || []).map((g) => [g.id, g]));
    shown = [d, gates];
    verdict(d, gates); alertsPanel(d.alerts); fuel(d, gates); oracle(d, gates); systems(d); redline(d); usage(d, gates); footer(d);
    $("updated").textContent = "Updated " + new Date().toLocaleTimeString("en-ZA", { hour: "2-digit", minute: "2-digit" });
  } catch (err) {
    $("updated").textContent = "Couldn't load: " + err.message;
  } finally { busy = false; }
}
$("refresh").addEventListener("click", () => load(true));
load(false); wsChip();
setInterval(() => { if (!document.hidden) load(false); }, 5 * 60 * 1000);
setInterval(() => { if (!document.hidden) wsChip(); }, 20 * 1000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) { load(false); wsChip(); } });
