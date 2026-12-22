// Renders only with textContent: no server or user text ever becomes HTML. The answer
// streams: each checked part shows as it arrives (events.js, ADR-0020).
import { readStream } from "./events.js";

const ACCESS_PT = {
  left: (n, total, ends) => `${n} de ${total} perguntas até ${ends}`,
  codeSent: "Enviamos o código. Ele vale por 15 minutos; veja também o spam.",
  deleted: "Pronto: seu e-mail e o contador foram apagados.",
  confirmDelete: "Apagar agora seu e-mail e o contador de perguntas?",
  errors: {
    "bad-email": "Confira o e-mail.",
    "no-consent": "Marque a caixa para receber o código pelo Gmail.",
    "too-soon": "Espere um minuto para pedir outro código.",
    "address-limit": "Este e-mail já recebeu códigos demais hoje. Tente amanhã.",
    "ip-limit": "Cadastros demais desta rede hoje. Tente amanhã.",
    "daily-limit": "O limite de e-mails de hoje acabou. Tente amanhã.",
    "expired": "O código ou o link expirou ou já foi usado. Peça outro.",
    "wrong-code": "Código errado. Confira e tente de novo.",
    "too-many-tries": "Tentativas demais. Peça outro código.",
    "no-session": "Sua sessão acabou. Entre de novo.",
  },
  failed: "Não deu para concluir agora. Tente de novo em instantes.",
  reasons: {
    "no-session": "Entre com seu e-mail, acima, para receber a resposta escrita pelo modelo. Por enquanto, só as fontes.",
    "email-quota": "Suas 10 perguntas destas 24 horas acabaram. Quando o prazo terminar, peça um novo código. Por enquanto, só as fontes.",
    "access-unavailable": "O cadastro está fora do ar agora. Por enquanto, só as fontes.",
    "visitor-limit": "Suas 10 respostas escritas de hoje acabaram; amanhã há mais 10. Por enquanto, só as fontes.",
    "daily-cap": "As respostas escritas de hoje, para todos os visitantes, acabaram; amanhã voltam. Por enquanto, só as fontes.",
    "cap-unavailable": "A resposta escrita está fora do ar agora. Por enquanto, só as fontes.",
  },
};
const ACCESS_EN = {
  left: (n, total, ends) => `${n} of ${total} questions until ${ends}`,
  codeSent: "Code sent. It works for 15 minutes; check your spam folder too.",
  deleted: "Done: your email and the counter were deleted.",
  confirmDelete: "Delete your email and the question counter now?",
  errors: {
    "bad-email": "Check the email address.",
    "no-consent": "Tick the box to get the code through Gmail.",
    "too-soon": "Wait a minute before asking for another code.",
    "address-limit": "This email got too many codes today. Try tomorrow.",
    "ip-limit": "Too many sign-ups from this network today. Try tomorrow.",
    "daily-limit": "Today's email limit is used up. Try tomorrow.",
    "expired": "The code or the link expired or was already used. Ask for another.",
    "wrong-code": "Wrong code. Check it and try again.",
    "too-many-tries": "Too many tries. Ask for another code.",
    "no-session": "Your session ended. Sign in again.",
  },
  failed: "That did not work right now. Try again in a moment.",
  reasons: {
    "no-session": "Sign in with your email, above, to get the answer written by the model. For now, the sources only.",
    "email-quota": "Your 10 questions for these 24 hours are used up. When they end, ask for a new code. For now, the sources only.",
    "access-unavailable": "Sign-in is down right now. For now, the sources only.",
    "visitor-limit": "Your 10 written answers for today are used up; tomorrow you get 10 more. For now, the sources only.",
    "daily-cap": "Today's written answers, for all visitors, are used up; they come back tomorrow. For now, the sources only.",
    "cap-unavailable": "The written answer is down right now. For now, the sources only.",
  },
};
const STRINGS = {
  en: {
    title: "Consumer law chat",
    subtitle: "Questions about Brazil's Consumer Defense Code and related laws; every answer cites the articles.",
    welcomeTitle: "Ask in your own words",
    welcomeText: "The answer explains what the law says and shows the passages it used. Start with an example:",
    placeholder: "Write your question about consumer law",
    sourcesTitle: "Sources in the law · official text, in Portuguese",
    inside: "See inside an answer →",
    banner: "Preview: search by meaning and source-only answers. The answer written by the model is not switched on yet.",
    bannerModel: "Answers are written by an AI model from the legal texts shown. They explain what the law says, without analyzing your case.",
    label: "Your question about Brazilian consumer law",
    ex1: "I bought something online and changed my mind. Can I return it?",
    ex2: "The product arrived broken. How long do I have to complain?",
    ex3: "My name was added to a debtors' list without notice. Is that allowed?",
    privacy: "Do not type personal data (name, CPF, address) or health information. The question is used only to search for the answer; technical logs keep the text for 14 days, with CPF, email, phone and card masked.",
    privacyBedrock: "Do not type personal data (name, CPF, address) or health information. The question, with CPF, email, phone and card masked, goes to an AI model on AWS, in the US, which does not keep it; technical logs keep the masked text for 14 days.",
    privacyModel: "Do not type personal data (name, CPF, address) or health information. The question, with CPF, email, phone and card masked, goes to Anthropic's model in the US, which keeps it for up to 30 days; technical logs keep the masked text for 14 days.",
    privacyOpen: "To count each visitor's 10 written answers a day, we keep for up to 2 days a code computed from your IP, which cannot be turned back into the IP.",
    contact: "Questions or requests about your data (access, deletion):",
    send: "Ask", wait: "Searching…", writing: "Writing the answer…", error: "Something went wrong. Try again.", other: "Português",
    accessLead: "To get the answer written by the model, sign in with your email: 10 questions every 24 hours; after that, just ask for a new code.",
    emailLabel: "Your email",
    transfer: "I agree that my email goes to Google (Gmail, in the US), which delivers the sign-in code.",
    accessNotice: "The portfolio's author keeps your email, when you signed in and how many questions you asked each day, until 7 days after your last use, to count your questions and to know who tried the portfolio. This data stays on AWS, in the US, and is used for nothing else; the sign-in email goes out through Gmail and is deleted from the sending account. You can delete it all sooner with \"Delete my data\" or through the contact in the footer; what stays is only a code that does not show the email, with the number of questions already asked, until the 24 hours end, so that deleting gives no new questions.",
    sendCode: "Get the code", codeLabel: "We sent a 6-digit code to your email", enter: "Sign in",
    otherEmail: "Use another email", linkEnter: "Sign in to the chat", signedInAs: "Signed in as",
    signout: "Sign out", delete: "Delete my data",
    ...ACCESS_EN,
  },
};
let lang = "pt";
const pt = {};
document.querySelectorAll("[data-i18n]").forEach((el) => { pt[el.dataset.i18n] = el.textContent; });
STRINGS.pt = { ...pt, ...ACCESS_PT, placeholder: document.getElementById("question").placeholder,
  sourcesTitle: "Fontes na lei", wait: "Buscando na lei…", writing: "Buscando na lei e escrevendo…",
  error: "Algo deu errado. Tente de novo.", other: "English" };

const $ = (id) => document.getElementById(id);

function setLang(next) {
  lang = next;
  document.documentElement.lang = lang === "pt" ? "pt-BR" : "en";
  document.querySelectorAll("[data-i18n]").forEach((el) => { el.textContent = STRINGS[lang][el.dataset.i18n]; });
  document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => { el.placeholder = STRINGS[lang][el.dataset.i18nPlaceholder]; });
  document.querySelectorAll(".sources-title").forEach((el) => { el.textContent = STRINGS[lang].sourcesTitle; });
  $("lang").textContent = STRINGS[lang].other;
  $("inside").href = lang === "en" ? "/demos/chat?lang=en" : "/demos/chat";
  if (account && account.signed_in) showAccount(account);
}

// Each question and its answer is a turn in the thread (index.html, #turn-template); the
// thread lives only in the page.
function newTurn(question, label) {
  const turn = $("turn-template").content.firstElementChild.cloneNode(true);
  turn.querySelector(".q").textContent = question;
  turn.querySelector(".typing-label").textContent = label;
  turn.querySelector(".sources-title").textContent = STRINGS[lang].sourcesTitle;
  $("welcome").hidden = true;
  $("thread").append(turn);
  turn.scrollIntoView({ block: "start", behavior: "smooth" });
  return turn;
}

function render(turn, data) {
  const in_ = (selector) => turn.querySelector(selector);
  in_(".typing").hidden = true;
  in_(".text").textContent = data.text;
  const reason = STRINGS[lang].reasons[data.reason];
  // The sign-in reasons only with the sign-in on; the limits' reasons always.
  const signIn = ["no-session", "email-quota", "access-unavailable"].includes(data.reason);
  in_(".reason").textContent = reason || "";
  in_(".reason").hidden = !(reason && (accessOn() || !signIn));
  in_(".notice").textContent = data.notice;
  const list = in_(".sources");
  list.replaceChildren();
  for (const source of data.sources) {
    const item = document.createElement("li");
    const link = document.createElement("a");
    link.textContent = source.label;
    if (source.url.startsWith("https://")) { link.href = source.url; link.rel = "noopener noreferrer"; link.target = "_blank"; }
    const excerpt = document.createElement("p");
    excerpt.className = "excerpt";
    excerpt.textContent = source.excerpt;
    excerpt.addEventListener("click", () => excerpt.classList.toggle("open"));
    item.append(link, excerpt);
    list.append(item);
  }
  in_(".sources-box").hidden = data.sources.length === 0;
}

async function ask(event) {
  event.preventDefault();
  const question = $("question").value.trim();
  if (!question || $("send").disabled) return;
  const send = $("send");
  const searching = document.querySelector("main").dataset.mode === "preview" ? "wait" : "writing";
  send.disabled = true;
  $("question").value = "";
  grow();
  const turn = newTurn(question, STRINGS[lang][searching]);
  try {
    const reply = await fetch("/api/ask/stream", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ question, lang }),
    });
    if (!reply.ok) throw new Error(String(reply.status));
    if (!reply.body || !(reply.headers.get("content-type") || "").includes("ndjson")) {
      render(turn, await reply.json());
      return;
    }
    const state = await readStream(reply.body, (now) => {
      if (now.end || !now.text) return;
      turn.querySelector(".typing").hidden = true;
      turn.querySelector(".text").textContent = now.text.trimStart();
    });
    if (state.failed) throw new Error("stream");
    render(turn, state.end);
    if (accessOn()) refreshAccount();
  } catch {
    render(turn, { text: STRINGS[lang].error, notice: "", sources: [] });
    turn.classList.add("failed");
  } finally {
    send.disabled = false;
    $("question").focus();
  }
}

/** The question box grows with its text, up to a limit (app.css). */
function grow() {
  const box = $("question");
  box.style.height = "auto";
  box.style.height = `${Math.min(box.scrollHeight, 200)}px`;
}

// The access flow (ADR-0022): sign-up, code or link, then a session cookie the page never
// sees (HttpOnly). The link carries its token in the fragment, which never reaches a
// server; it is spent only when the visitor presses the button, so a mail scanner that
// opens the link spends nothing.
const accessOn = () => document.querySelector("main").dataset.access === "on";
let account = null;
let pending = null;

function show(view) {
  for (const id of ["signup", "code-form", "link-box", "account"]) $(id).hidden = id !== view;
}

function say(text) { $("access-message").textContent = text || ""; }

function showAccount(data) {
  account = data;
  if (!data.signed_in) { show(pending ? "code-form" : "signup"); return; }
  $("account-email").textContent = data.email;
  const ends = new Date(data.window_ends_at * 1000).toLocaleString(lang === "en" ? "en-US" : "pt-BR",
    { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  $("account-left").textContent = STRINGS[lang].left(data.questions_left, data.questions, ends);
  show("account");
}

async function post(path, body) {
  const reply = await fetch(path, {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body || {}),
  });
  const data = await reply.json().catch(() => ({}));
  if (!reply.ok) throw new Error(data.error || "failed");
  return data;
}

function failed(error) {
  say(STRINGS[lang].errors[error.message] || STRINGS[lang].failed);
}

async function refreshAccount() {
  try {
    const reply = await fetch("/api/access/me");
    if (reply.ok) showAccount(await reply.json());
  } catch { /* the next answer tries again */ }
}

async function signUp(event) {
  event.preventDefault();
  say("");
  $("signup-send").disabled = true;
  try {
    const data = await post("/api/access/start", { email: $("email").value, transfer: $("transfer").checked, lang });
    pending = data.pending;
    show("code-form");
    say(STRINGS[lang].codeSent);
    $("code").focus();
  } catch (error) { failed(error); } finally { $("signup-send").disabled = false; }
}

async function enterCode(event) {
  event.preventDefault();
  try {
    const data = await post("/api/access/code", { pending, code: $("code").value.trim() });
    pending = null;
    $("code").value = "";
    say("");
    showAccount(data);
  } catch (error) {
    failed(error);
    if (["expired", "too-many-tries"].includes(error.message)) { pending = null; show("signup"); }
  }
}

async function enterLink(token) {
  try {
    showAccount(await post("/api/access/link", { token }));
    say("");
  } catch (error) { failed(error); show("signup"); }
}

async function signOut() {
  try { showAccount(await post("/api/access/signout")); say(""); } catch (error) { failed(error); }
}

async function deleteData() {
  if (!confirm(STRINGS[lang].confirmDelete)) return;
  try { showAccount(await post("/api/access/delete")); say(STRINGS[lang].deleted); } catch (error) { failed(error); }
}

function startAccess() {
  if (!accessOn()) return;
  $("signup-form").addEventListener("submit", signUp);
  $("code-form").addEventListener("submit", enterCode);
  $("other-email").addEventListener("click", () => { pending = null; say(""); show("signup"); });
  $("signout").addEventListener("click", signOut);
  $("delete").addEventListener("click", deleteData);
  $("link-enter").addEventListener("click", () => { if (linkToken) enterLink(linkToken); linkToken = null; });
  window.addEventListener("hashchange", fromLink);  // the link opened in a tab already on the page
  if (!fromLink()) refreshAccount();
}

let linkToken = null;

function fromLink() {
  const hash = new URLSearchParams(location.hash.slice(1));
  const token = hash.get("entrar");
  if (!token) return false;
  if (hash.get("lang") === "en") setLang("en");
  history.replaceState(null, "", location.pathname + location.search);  // the token leaves the address bar
  linkToken = token;
  say("");
  show("link-box");
  return true;
}

$("lang").addEventListener("click", () => setLang(lang === "pt" ? "en" : "pt"));
if (new URLSearchParams(location.search).get("lang") === "en") setLang("en");
$("ask").addEventListener("submit", ask);
$("question").addEventListener("input", grow);
$("question").addEventListener("keydown", (event) => {  // Enter asks; Shift+Enter is a new line
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); $("ask").requestSubmit(); }
});
document.querySelectorAll(".example").forEach((button) => {
  button.addEventListener("click", () => { $("question").value = button.textContent; $("ask").requestSubmit(); });
});
startAccess();
