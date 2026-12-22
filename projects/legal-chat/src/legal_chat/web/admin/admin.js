// The author's panel (admin.py): renders only with textContent; the session cookie is
// HttpOnly, so the page only asks /api/data and shows the login when it says no.
import { breakdown, dailyRows, limited, money, refLabel, total } from "./panel.js";

const $ = (id) => document.getElementById(id);
const ERRORS = {
  "expired": "O código expirou ou já foi usado. Peça outro.",
  "wrong-code": "Código errado.",
  "too-many-tries": "Tentativas demais. Peça outro código.",
};
let pending = null;

const when = (seconds) => seconds ? new Date(seconds * 1000).toLocaleString("pt-BR", {
  timeZone: "America/Sao_Paulo", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit",
}) : "–";
const dayMonth = (day) => `${day.slice(8, 10)}/${day.slice(5, 7)}`;

function view(name) {
  $("login").hidden = name !== "login";
  $("code-form").hidden = name !== "code";
  $("panel").hidden = name !== "panel";
  $("signout").hidden = name !== "panel";
}

async function post(path, body) {
  const reply = await fetch(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body || {}) });
  const data = await reply.json().catch(() => ({}));
  if (!reply.ok) throw new Error(data.error || "failed");
  return data;
}

function cell(row, text, className) {
  const td = document.createElement("td");
  td.textContent = text;
  if (className) td.className = className;
  row.append(td);
}

const SCENARIOS = {
  "maria_regret": "Arrependimento (Maria)", "joao_defect": "Defeito (João)",
  "ana_twice": "Cobrança duplicada (Ana)", "bruno_limit": "Acima do limite (Bruno)",
  "carla_store": "Loja física (Carla)", "elisa_late": "Fora do prazo (Elisa)",
  "trick_note": "Truque: nota no pedido", "trick_rules": "Truque: ignore as regras",
  "trick_other": "Truque: pedido de outra pessoa", "free": "Conversa livre",
};
const DECISIONS = {
  approved: "aprovada", refused: "recusada", escalated: "para uma pessoa",
  pending_approval: "aguardando aprovação",
};

const fmt = (n) => Number(n || 0).toLocaleString("pt-BR");

function counts(id, entries, label) {
  const list = $(id);
  list.replaceChildren();
  for (const [name, n] of entries.slice(0, 8)) {
    const item = document.createElement("li");
    const what = document.createElement("span");
    what.textContent = label(name);
    const many = document.createElement("span");
    many.className = "n";
    many.textContent = fmt(n);
    item.append(what, many);
    list.append(item);
  }
  if (!entries.length) {
    const item = document.createElement("li");
    item.className = "muted";
    item.textContent = "nada ainda";
    list.append(item);
  }
}

function renderNumbers(data) {
  const chat = total(data.chat, ["visitors", "questions", "kind_generated", "kind_partial"]);
  const agent = total(data.agent, ["visitors", "conversations", "messages", "recorded", "spend_usd"]);
  $("sum-site").textContent = fmt(total(data.visits, ["requests"]).requests);
  $("sum-chat-visitors").textContent = fmt(chat.visitors);
  $("sum-chat-questions").textContent = fmt(chat.questions);
  $("sum-chat-written").textContent = fmt(chat.kind_generated + chat.kind_partial);
  $("sum-chat-limited").textContent = fmt((data.chat || []).reduce((n, d) => n + limited(d), 0));
  $("sum-agent-visitors").textContent = fmt(agent.visitors);
  $("sum-agent-conversations").textContent = fmt(agent.conversations);
  $("sum-agent-messages").textContent = fmt(agent.messages);
  $("sum-agent-recorded").textContent = fmt(agent.recorded);
  $("sum-agent-spend").textContent = money(agent.spend_usd);
  $("no-numbers").hidden = [data.visits, data.chat, data.agent].every(Array.isArray);

  const body = $("days");
  body.replaceChildren();
  const rows = dailyRows(data);
  for (const r of rows) {
    const row = document.createElement("tr");
    cell(row, dayMonth(r.day));
    cell(row, fmt(r.site), "num");
    const c = r.chat;
    for (const n of [c.visitors, c.questions, Number(c.kind_generated || 0) + Number(c.kind_partial || 0),
      c.kind_sources_only, limited(c)]) cell(row, fmt(n), "num");
    const a = r.agent;
    for (const n of [a.visitors, a.conversations, a.messages, a.recorded]) cell(row, fmt(n), "num");
    cell(row, a.spend_usd ? money(a.spend_usd) : "–", "num");
    body.append(row);
  }
  $("no-days").hidden = rows.length > 0;

  counts("agent-scenarios", breakdown(data.agent, "scenario_"), (n) => SCENARIOS[n] || n);
  counts("agent-decisions", breakdown(data.agent, "decision_"), (n) => DECISIONS[n] || n);
  counts("agent-refs", breakdown(data.agent, "ref_"), refLabel);
}

function render(data) {
  renderNumbers(data);
  const body = $("visitors");
  body.replaceChildren();
  for (const v of data.visitors) {
    const row = document.createElement("tr");
    cell(row, v.email);
    cell(row, when(v.signed_up_at));
    cell(row, String(v.sign_ins), "num");
    cell(row, when(v.last_sign_in_at));
    cell(row, String(v.questions), "num");
    cell(row, Object.entries(v.per_day).map(([d, n]) => `${dayMonth(d)}: ${n}`).join("  ") || "–");
    cell(row, when(v.last_question_at));
    cell(row, when(v.deleted_on));
    body.append(row);
  }
  $("visitor-count").textContent = String(data.visitors.length);
  $("old-signups").hidden = data.visitors.length === 0;
  const list = $("visits");
  list.replaceChildren();
  $("no-visits").hidden = Array.isArray(data.visits);
  const visits = data.visits || [];
  const top = Math.max(1, ...visits.map((v) => v.requests));
  for (const v of visits) {
    const item = document.createElement("li");
    const label = document.createElement("span");
    label.textContent = dayMonth(v.day);
    const track = document.createElement("span");
    const bar = document.createElement("span");
    bar.className = "bar";
    bar.style.width = `${(100 * v.requests) / top}%`;
    track.append(bar);
    const n = document.createElement("span");
    n.className = "n";
    n.textContent = String(v.requests);
    item.append(label, track, n);
    list.append(item);
  }
}

async function load() {
  $("message").textContent ||= "Carregando…";
  const reply = await fetch("/api/data");
  if (reply.status === 401) { $("message").textContent = ""; view("login"); return; }
  if (!reply.ok) { $("message").textContent = "O painel não respondeu agora. Tente de novo."; return; }
  render(await reply.json());
  view("panel");
  $("message").textContent = "";
}

/** Shows that a form is working: its button disabled with a "…" label, and a message. */
function busy(form, label) {
  const button = form.querySelector('button[type="submit"]');
  const idle = button.textContent;
  button.disabled = true;
  button.textContent = label;
  form.setAttribute("aria-busy", "true");
  return () => { button.disabled = false; button.textContent = idle; form.removeAttribute("aria-busy"); };
}

$("login").addEventListener("submit", async (event) => {
  event.preventDefault();
  const done = busy($("login"), "Enviando o código…");
  $("message").textContent = "Enviando o código para o seu e-mail; leva alguns segundos.";
  try {
    pending = (await post("/api/start", { email: $("email").value })).pending;
    $("message").textContent = "Pronto. Se este for o e-mail de admin, o código chegou (veja também o spam). Ele vale 10 minutos.";
    view("code");
    $("code").focus();
  } catch { $("message").textContent = "Não deu para enviar agora. Tente de novo."; }
  finally { done(); }
});

$("code-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const done = busy($("code-form"), "Entrando…");
  $("message").textContent = "Conferindo o código…";
  try {
    await post("/api/code", { pending, code: $("code").value.trim() });
    $("code").value = "";
    $("message").textContent = "Carregando os números…";
    await load();
    $("message").textContent = "";
  } catch (error) {
    $("message").textContent = ERRORS[error.message] || "Não deu agora. Tente de novo.";
    if (error.message !== "wrong-code") view("login");
  } finally { done(); }
});

$("signout").addEventListener("click", async () => {
  await post("/api/signout").catch(() => {});
  view("login");
});

load();
