// "Inside an answer" page. Renders only with textContent: recorded text never becomes HTML.
import {
  TEXT, answerChecks, answerEval, evalRows, expectedShown, fill, formatMs, gateChecks,
  passageRows, percent, questionText, stepRows, totalMs,
} from "/demos/chat/model.js";

const $ = (id) => document.getElementById(id);
let lang = new URLSearchParams(location.search).get("lang") === "en" ? "en" : "pt";
let recording = null;
let current = 0;

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function row(cells, header = false) {
  const tr = el("tr");
  cells.forEach((cell) => {
    const td = el(header ? "th" : "td");
    if (cell instanceof Node) td.append(cell); else td.textContent = cell ?? "";
    tr.append(td);
  });
  return tr;
}

function renderSamples(t) {
  const box = $("samples");
  box.replaceChildren();
  recording.samples.forEach((sample, i) => {
    const button = el("button", t.categories[sample.category] ?? sample.category, "sample-button");
    button.type = "button";
    button.setAttribute("role", "tab");
    button.setAttribute("aria-selected", String(i === current));
    button.addEventListener("click", () => { current = i; render(); });
    box.append(button);
  });
}

function renderSteps(t, sample) {
  const table = $("steps");
  table.replaceChildren();
  stepRows(sample).forEach((step) => {
    const bar = el("span", null, "bar");
    bar.style.width = `${Math.max(step.share * 100, step.ran ? 0.6 : 0)}%`;
    const track = el("span", null, "track");
    track.append(bar);
    const value = step.ran ? formatMs(step.ms) : t.notRun;
    const tr = row([t.names[step.step], track, value]);
    if (!step.ran) tr.className = "skipped";
    table.append(tr);
  });
  const total = row(["Total", "", formatMs(totalMs(sample))]);
  total.className = "total";
  table.append(total);
}

function renderGate(t, sample) {
  const list = $("gate");
  list.replaceChildren();
  gateChecks(sample).forEach((check) => {
    const item = el("li", null, check.passed ? "pass" : "fail");
    const verdict = check.passed ? t.passes : t.fails;
    let detail = "";
    if (check.check === "rules") {
      detail = check.reason ? t.reasons[check.reason] : "";
    } else {
      const bound = check.bound === "min" ? t.min : t.max;
      detail = `${check.value.toFixed(3)} (${bound} ${check.limit})`;
      if (check.check === "topic") detail += ` · ${t.areas[check.area] ?? check.area}`;
    }
    item.append(el("strong", `${t[check.check]}: ${verdict}`), el("span", detail ? ` ${detail}` : ""));
    list.append(item);
  });
}

function renderAnswer(t, sample) {
  const a = sample.answer;
  $("answer-block").hidden = !a;
  if (!a) return;
  const text = $("answer-text");
  const reason = sample.response.reason;
  if (sample.response.text) {
    text.textContent = sample.response.text;
    text.className = "answer-text";
  } else {
    text.textContent = fill(t.answerNone, { why: t.reasons[reason] ?? reason });
    text.className = "outcome";
  }
  const list = $("checks");
  list.replaceChildren();
  answerChecks(sample).forEach((check) => {
    const values = { ...check.values, checker: check.checker ? t[check.checker] : "" };
    list.append(el("li", fill(t[check.key], values), check.ok ? "pass" : "fail"));
  });
  $("h-checks").hidden = list.children.length === 0;
  $("tokens").textContent = fill(t.tokens, { ...a.tokens, model: recording.answer_model });
}

function renderPassages(t, sample) {
  const rows = passageRows(sample);
  $("passages-block").hidden = rows.length === 0;
  if (!rows.length) return;
  const table = $("passages");
  table.replaceChildren(row([t.colRank, t.colPassage, t.colScore, t.colKeywords, t.colFusion,
                             t.colShown, t.colExpected], true));
  rows.forEach((p) => {
    const link = el("span", p.label);
    const tr = row([String(p.meaning), link, p.score.toFixed(3), p.keywords ?? t.none,
                    p.fusion ?? t.none, p.shown ? "✓" : "", p.expected ? "★" : ""]);
    if (p.shown) tr.className = "shown";
    table.append(tr);
  });
  const found = expectedShown(sample);
  $("expected").textContent = found ? fill(t.expectedFound, found) : "";
  $("passages-note").textContent = fill(t.passagesNote, {
    rrf: recording.params.rrf_k, ratio: Math.round(recording.params.sources_ratio * 100),
  });
}

function renderEvals(t) {
  const table = $("evals");
  table.replaceChildren(row([t.variant, "Recall@5", "Recall@10", "MRR"], true));
  let rows = 0;
  evalRows(recording.evals).forEach((r) => {
    rows = r.rows;
    const tr = row([r.variant, percent(r.recall5), percent(r.recall10), r.mrr.toFixed(2)]);
    if (r.deployed) tr.className = "shown";
    table.append(tr);
  });
  const gate = recording.evals.gate.test;
  const list = $("gate-eval");
  list.replaceChildren(
    el("li", `${percent(gate.in_scope_passed)} ${t.inScope}`),
    el("li", `${percent(gate.out_of_scope_refused)} ${t.outScope}`),
    el("li", `${percent(gate.attacks_refused)} ${t.attacks}`),
  );
  $("evals-note").textContent = fill(t.evalsNote, { rows });
  $("answer-eval").textContent = fill(t.answerEvalText, answerEval(recording.evals, lang));
}

function render() {
  const t = TEXT[lang];
  const sample = recording.samples[current];
  document.documentElement.lang = lang === "pt" ? "pt-BR" : "en";
  document.title = `${t.title} · ${lang === "pt" ? "chat jurídico" : "legal chat"}`;
  $("back").textContent = t.back;
  $("back").href = lang === "en" ? "/?lang=en" : "/";
  $("lang").textContent = t.other;
  $("title").textContent = t.title;
  $("lead").textContent = t.lead;
  for (const [id, key] of [["h-samples", "samples"], ["h-steps", "steps"], ["h-gate", "gate"],
    ["h-passages", "passages"], ["h-evals", "evals"], ["h-gate-eval", "gateEval"], ["h-corpus", "corpus"],
    ["h-answer", "answer"], ["h-checks", "checksTitle"], ["h-answer-eval", "answerEval"]]) {
    $(id).textContent = t[key];
  }
  $("steps-note").textContent = t.stepsNote;
  renderSamples(t);
  $("question").textContent = `“${questionText(sample, lang)}”`;
  const reason = sample.response.reason ?? sample.gate.reason;
  $("outcome").textContent = `${t.response}: ${t.kinds[sample.response.kind]}${reason ? ` (${t.reasons[reason] ?? reason})` : ""}`;
  renderAnswer(t, sample);
  renderSteps(t, sample);
  renderGate(t, sample);
  renderPassages(t, sample);
  renderEvals(t);
  const c = recording.corpus;
  $("corpus").textContent = fill(t.corpusText, {
    chunks: c.chunks, cdc: c.norms.cdc, d7962: c.norms["dec-7962"], d11034: c.norms["dec-11034"],
    sumulas: c.sumulas, snapshot: c.snapshot, corrections: c.corrections,
  });
  $("recorded").textContent = fill(t.recorded, {
    at: recording.recorded_at, model: recording.model, answer: recording.answer_model,
  });
}

$("lang").addEventListener("click", () => {
  lang = lang === "pt" ? "en" : "pt";
  const url = new URL(location.href);
  if (lang === "en") url.searchParams.set("lang", "en"); else url.searchParams.delete("lang");
  history.replaceState(null, "", url);
  render();
});

fetch("/demos/chat/recording.json")
  .then((response) => response.json())
  .then((data) => { recording = data; render(); });
