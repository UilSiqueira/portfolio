// The author's panel (admin.py): renders only with textContent; the session cookie is
// HttpOnly, so the page only asks /api/data and shows the login when it says no.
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

function render(data) {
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
  $("no-visitors").hidden = data.visitors.length > 0;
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
  const reply = await fetch("/api/data");
  if (reply.status === 401) { view("login"); return; }
  if (!reply.ok) { $("message").textContent = "O painel não respondeu agora. Tente de novo."; return; }
  render(await reply.json());
  view("panel");
}

$("login").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    pending = (await post("/api/start", { email: $("email").value })).pending;
    $("message").textContent = "Se este for o e-mail de admin, o código chegou (veja também o spam).";
    view("code");
    $("code").focus();
  } catch { $("message").textContent = "Não deu agora. Tente de novo."; }
});

$("code-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await post("/api/code", { pending, code: $("code").value.trim() });
    $("code").value = "";
    $("message").textContent = "";
    await load();
  } catch (error) {
    $("message").textContent = ERRORS[error.message] || "Não deu agora. Tente de novo.";
    if (error.message !== "wrong-code") view("login");
  }
});

$("signout").addEventListener("click", async () => {
  await post("/api/signout").catch(() => {});
  view("login");
});

load();
