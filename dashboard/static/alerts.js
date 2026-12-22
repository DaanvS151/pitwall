// The Alerts panel: what is down, what is quiet, and what reached the phone. Uses h(), $(), pill(), more() from dash.js.
"use strict";

const AL_NAMES = { mediaserver: "MEDIASERVER", pitwall: "Pitwall" };
const AL = { waiting: null, say: "" };           // the request pitwall-health hasn't carried out yet
function alTime(t) {
  const d = new Date(t * 1000), hm = d.toLocaleTimeString("en-ZA", { hour: "2-digit", minute: "2-digit" });
  if (d.toDateString() === new Date().toDateString()) return hm;
  return d.toLocaleDateString("en-ZA", { weekday: "short", day: "numeric", month: "short" }) + " " + hm;
}

// For the headline at the top of the page.
function alertItems(a) {
  if (!a) return [];
  if (a.stale) return [{ state: "red", msg: `The alert job hasn't run since ${alTime(a.at)}: alerts won't reach your phone` }];
  return Object.values(a.areas).flatMap((m) => m.incidents.map((i) => ({
    state: m.quiet_now ? "grey" : i.priority >= 4 ? "red" : "amber", quiet: m.quiet_now,
    msg: `${i.title}, since ${alTime(i.since)}${m.quiet_now ? " (quiet)" : ""}` })));
}

function alertsPanel(a) {
  const box = $("alerts");
  if (!a) return box.replaceChildren(h("p", { class: "muted", text: "No alert data. pitwall-health hasn't run yet." }));
  if (AL.waiting && a.request_id === AL.waiting) { AL.waiting = null; AL.say = ""; }
  const machine = (id) => {
    const m = a.areas[id], open = m.incidents, q = m.quiet;
    const state = m.quiet_now ? "grey" : open.length ? (open.some((i) => i.priority >= 4) ? "red" : "amber") : "green";
    const label = m.quiet_now ? "Quiet" : m.switched_off ? "Switched off" : open.length ? "Needs you" : "Fine";
    const btn = (text, body, title) => h("button", { class: "al-btn", title, disabled: AL.waiting ? "" : null, onclick: () => ask(body), text });
    return h("div", { class: "al-machine" },
      h("div", { class: "al-hd" }, h("b", { text: AL_NAMES[id] }), pill(state, label)),
      open.map((i) => h("p", { class: "al-open" }, h("b", { text: `${i.title}, since ${alTime(i.since)}. ` }), i.text)),
      !open.length && !q && h("p", { class: "muted", text: m.switched_off ? "It said it was switching off, so this is no alarm." : "Nothing open." }),
      q && h("p", { class: "muted", text: "No alerts until " + (q.until ? alTime(q.until) : "it has been fine for an hour") + "." }),
      h("div", { class: "al-btns" }, q
        ? btn("Watch it again", { action: "resume", area: id })
        : [btn("I'm working on it", { action: "quiet", area: id, minutes: null }, "No alerts until it has been fine for an hour"),
           btn("Quiet for 3 hours", { action: "quiet", area: id, minutes: 180 })]));
  };
  const rows = (list) => h("ul", { class: "al-list" }, list);
  box.replaceChildren(
    h("div", { class: "al-machines" }, machine("mediaserver"), machine("pitwall")),
    h("p", { class: "al-say", role: "status", text: AL.say }),
    more(`Sent to your phone (${a.recent.length})`, a.recent.length
      ? rows(a.recent.slice().reverse().map((r) => h("li", {}, h("span", { class: "muted", text: alTime(r.at) }), r.title)))
      : h("p", { class: "muted", text: "Nothing yet." })),
    a.summary.length ? more(`Too small for an alert (${a.summary.length})`, rows(a.summary.map((t) => h("li", {}, t))),
      h("p", { class: "muted", text: "These go into one message in the morning." })) : "",
    a.deadman ? "" : h("p", { class: "muted", text: "Nothing outside Pitwall would notice if Pitwall itself went down." }));
}

async function ask(body) {
  AL.say = "Asking…"; AL.waiting = "…"; await alertsRefresh();
  try {
    const r = await fetch("/api/alerts", { method: "POST", headers: { "Content-Type": "application/json", "X-Pitwall-Wake": "1" }, body: JSON.stringify(body) });
    const j = await r.json();
    if (!j.ok) throw new Error(j.message || "It didn't work.");
    AL.waiting = j.id; AL.say = "Done. It takes effect within a minute.";
    for (let i = 0; i < 25 && AL.waiting === j.id; i++) { await alertsRefresh(); await new Promise((ok) => setTimeout(ok, 4000)); }
    if (AL.waiting === j.id) { AL.waiting = null; AL.say = "The alert job hasn't picked this up. Is pitwall-health running?"; }
  } catch (err) { AL.waiting = null; AL.say = err.message; }
  await alertsRefresh();
}
async function alertsRefresh() {
  try {
    const a = (await (await fetch("/api/alerts", { cache: "no-store" })).json()).alerts;
    alertsPanel(a);
    if (shown) { shown[0].alerts = a; verdict(...shown); }
  } catch { /* the next full load shows it */ }
}
setInterval(() => { if (!document.hidden && !AL.waiting) alertsRefresh(); }, 60 * 1000);
