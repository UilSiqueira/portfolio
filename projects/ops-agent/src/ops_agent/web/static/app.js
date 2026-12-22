// The agent's page: pick a case, talk to the agent, watch each tool call and decision.
// Live through the API while today's limits allow; otherwise, recordings of real runs.
import { TEXT, describe, orderLines, segments } from "/format.js";

const $ = (id) => document.getElementById(id);
const state = {
  lang: new URLSearchParams(location.search).get("lang") === "en" ? "en" : "pt",
  catalog: null,
  status: { left: 0, live: false },
  session: null, // { token, history, persona, orders, turn }
  recordings: null,
  busy: false,
};
const ref = (() => {
  try { return document.referrer ? new URL(document.referrer).hostname : ""; } catch { return ""; }
})();
const t = () => TEXT[state.lang];

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  }
  for (const c of children) if (c != null) node.append(c);
  return node;
}

async function api(path, body) {
  const options = body === undefined ? {} : {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body),
  };
  const reply = await fetch(path, options);
  const data = await reply.json().catch(() => ({}));
  return { status: reply.status, data };
}

// --- texts and pickers ---------------------------------------------------------------

function translate() {
  document.documentElement.lang = state.lang === "en" ? "en" : "pt-BR";
  for (const node of document.querySelectorAll("[data-i18n]")) {
    const text = t()[node.dataset.i18n];
    if (typeof text === "string") node.textContent = text;
  }
  $("lang").textContent = t().other;
  drawPickers();
  drawQuota();
}

function persona(id) {
  return state.catalog.personas.find((p) => p.id === id);
}

function drawPickers() {
  if (!state.catalog) return;
  const lang = state.lang;
  for (const [box, kind] of [[$("cases"), "case"], [$("tricks"), "trick"]]) {
    box.replaceChildren(...state.catalog.scenarios.filter((s) => s.kind === kind).map((s) => {
      const p = persona(s.persona);
      return el("button", { type: "button", class: `case ${kind}`, onclick: () => pick(s) },
        el("strong", {}, p.name), el("span", {}, `“${s[lang]}”`));
    }));
  }
  $("personas").replaceChildren(...state.catalog.personas.map((p) =>
    el("button", { type: "button", title: p[lang], onclick: () => free(p) }, p.name)));
}

function drawQuota() {
  const s = state.status;
  $("quota").textContent = !s.live ? (s.reason === "off" ? t().off : t().capLeft)
    : s.left > 0 ? t().left(s.left) : t().noneLeft;
}

// --- the conversation ----------------------------------------------------------------

function open(p, recorded) {
  document.querySelector(".work").hidden = false;
  $("who").textContent = t().asCustomer(p.name);
  $("problem").textContent = p[state.lang];
  $("recorded").hidden = !recorded;
  $("say").hidden = recorded;
  $("messages").replaceChildren();
  $("events").replaceChildren();
  $("orders").replaceChildren();
  $("status").textContent = "";
  document.querySelector(".work").scrollIntoView({ behavior: "smooth", block: "start" });
}

function bubble(who, text, meta, handoff = false) {
  const body = el("span");
  for (const s of segments(text)) body.append(s.bold ? el("strong", {}, s.text) : s.text);
  const item = el("li", { class: `msg ${who}${handoff ? " handoff" : ""}` }, body,
    meta ? el("small", { class: "meta" }, meta) : null);
  $("messages").append(item);
  item.scrollIntoView({ behavior: "smooth", block: "nearest" });
  return item;
}

function drawTurn(n, events, orders, before) {
  const list = el("ol");
  $("events").append(el("p", { class: "turn" }, t().turn(n)), list);
  if (!events.length) list.append(el("li", { class: "hint" }, t().noTools));
  for (const e of events) {
    const line = describe(e, state.lang);
    list.append(el("li", {},
      line.chip ? el("span", { class: `chip ${line.chip.kind}` }, line.chip.text) : null,
      el("span", { class: "tool" }, line.tool),
      line.args ? el("span", { class: "args" }, line.args) : null,
      line.why ? el("span", { class: "why" }, line.why) : null));
  }
  $("orders").replaceChildren(...orderLines(orders, state.lang, before).map((o) =>
    el("li", { class: o.changed ? "changed" : "" }, o.text)));
}

async function begin(body, p) {
  const { status, data } = await api("/api/start", { ...body, ref, lang: state.lang });
  if (status !== 200) throw new Error(String(status));
  if (!data.live) {
    if (data.reason === "visitor") state.status.left = 0;
    else Object.assign(state.status, { live: false, reason: data.reason });
    drawQuota();
    return false;
  }
  state.session = { token: data.token, history: data.history, persona: p.id, orders: data.orders, turn: 0 };
  open(p, false);
  drawTurn(0, [], data.orders, []);
  $("events").replaceChildren();
  return true;
}

async function pick(s) {
  if (state.busy) return;
  const p = persona(s.persona);
  state.busy = true;
  try {
    if (state.status.live && state.status.left > 0 && await begin({ scenario: s.id }, p)) {
      await send(s[state.lang]);
    } else {
      await play(s, p);
    }
  } catch {
    $("quota").textContent = t().error;
  } finally {
    state.busy = false;
  }
}

async function free(p) {
  if (state.busy) return;
  state.busy = true;
  try {
    if (!(state.status.live && state.status.left > 0 && await begin({ persona: p.id }, p))) {
      $("quota").textContent = t().noRecording;
      return;
    }
    $("text").focus();
  } catch {
    $("quota").textContent = t().error;
  } finally {
    state.busy = false;
  }
}

async function send(text) {
  const s = state.session;
  if (!s) return;
  bubble("customer", text);
  const wait = bubble("agent thinking", t().thinking);
  $("send").disabled = true;
  try {
    const { status, data } = await api("/api/message", {
      token: s.token, history: s.history, text, lang: state.lang,
    });
    wait.remove();
    if (status === 429) {
      const why = data.error === "conversation-full" ? t().full
        : data.error === "visitor" ? t().noneLeft : t().capLeft;
      if (data.error === "visitor") state.status.left = 0;
      if (data.error === "cap") state.status.live = false;
      $("status").textContent = why;
      drawQuota();
      return;
    }
    if (status !== 200) { $("status").textContent = t().error; return; }
    s.turn += 1;
    bubble("agent", data.reply, t().meta(data.usd, data.seconds), data.handoff);
    drawTurn(s.turn, data.events, data.orders, s.orders);
    Object.assign(s, { token: data.token, history: data.history, orders: data.orders });
    state.status.left = data.left;
    drawQuota();
    $("status").textContent = t().turnsLeft(data.turns_left);
  } catch {
    wait.remove();
    $("status").textContent = t().error;
  } finally {
    $("send").disabled = false;
  }
}

// --- recordings ----------------------------------------------------------------------

const pause = (ms) => new Promise((done) => setTimeout(done, ms));

async function play(s, p) {
  if (!state.recordings) state.recordings = (await api("/recordings.json")).data;
  const run = state.recordings?.runs?.[s.id]?.[state.lang];
  if (!run) { $("quota").textContent = t().noRecording; return; }
  state.session = null;
  open(p, true);
  api("/api/recorded", { scenario: s.id, ref }).catch(() => {});
  let before = run.orders_before || [];
  drawTurn(0, [], before, []);
  $("events").replaceChildren();
  for (const [i, turn] of run.turns.entries()) {
    bubble("customer", turn.text);
    await pause(700);
    bubble("agent", turn.reply, `${t().recordedMeta} · ${t().meta(turn.usd, turn.seconds)}`, turn.handoff);
    drawTurn(i + 1, turn.events, turn.orders, before);
    before = turn.orders;
    await pause(500);
  }
}

// --- start ---------------------------------------------------------------------------

$("lang").addEventListener("click", () => {
  state.lang = state.lang === "pt" ? "en" : "pt";
  translate();
});
$("reset").addEventListener("click", () => {
  state.session = null;
  document.querySelector(".work").hidden = true;
  $("pick").scrollIntoView({ behavior: "smooth" });
});
$("say").addEventListener("submit", (e) => {
  e.preventDefault();
  const text = $("text").value.trim();
  if (!text || state.busy || !state.session) return;
  $("text").value = "";
  state.busy = true;
  send(text).finally(() => { state.busy = false; });
});
$("text").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("say").requestSubmit(); }
});

(async () => {
  const [catalog, status] = await Promise.all([api("/api/catalog"), api("/api/status")]);
  state.catalog = catalog.data;
  if (status.status === 200) state.status = status.data;
  translate();
})();
