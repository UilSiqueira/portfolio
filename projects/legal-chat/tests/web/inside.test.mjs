// The "inside an answer" page logic, checked against the committed recording.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import {
  STEPS, TEXT, answerChecks, answerEval, evalRows, expectedShown, fill, formatMs, gateChecks,
  passageRows, questionText, rate, stepRows, totalMs,
} from "../../src/legal_chat/web/inside/model.js";

const recording = JSON.parse(
  readFileSync(new URL("../../src/legal_chat/web/inside/recording.json", import.meta.url), "utf-8"),
);
const byId = Object.fromEntries(recording.samples.map((s) => [s.id, s]));

function keys(obj, prefix = "") {
  return Object.entries(obj).flatMap(([k, v]) =>
    v && typeof v === "object" ? keys(v, `${prefix}${k}.`) : [`${prefix}${k}`]);
}

test("both languages carry the same strings", () => {
  assert.deepEqual(keys(TEXT.pt).filter((k) => !k.startsWith("questions.")).sort(),
                   keys(TEXT.en).filter((k) => !k.startsWith("questions.")).sort());
  for (const sample of recording.samples) {
    assert.ok(TEXT.en.questions[sample.id], `no English text for ${sample.id}`);
    assert.ok(TEXT.pt.categories[sample.category], `no label for ${sample.category}`);
    assert.ok(TEXT.pt.kinds[sample.response.kind]);
    if (sample.response.reason) assert.ok(TEXT.pt.reasons[sample.response.reason], sample.response.reason);
  }
  for (const step of STEPS) assert.ok(TEXT.pt.names[step] && TEXT.en.names[step]);
});

test("every step is listed in order; the model runs only past the gate", () => {
  for (const sample of recording.samples) {
    const rows = stepRows(sample);
    const ran = Object.fromEntries(rows.map((r) => [r.step, r.ran]));
    assert.deepEqual(rows.map((r) => r.step), STEPS);
    assert.ok(rows.every((r) => r.share >= 0 && r.share <= 1));
    assert.ok(totalMs(sample) > 0);
    assert.equal(ran.model, sample.gate.allowed, sample.id);
    assert.equal(ran.checks, ran.model, sample.id);
    if (!ran.model) assert.equal(ran.grounding, false, sample.id);
    assert.equal(Boolean(sample.answer), ran.model, sample.id);
  }
});

test("a written answer passed every check, and its checks say so", () => {
  const written = recording.samples.filter((s) => s.response.kind === "generated");
  assert.ok(written.length >= 2, "at least two samples with a written answer");
  for (const sample of written) {
    assert.ok(sample.response.text.length > 0);
    assert.ok(sample.response.cited.length >= 1);
    const checks = answerChecks(sample);
    assert.ok(checks.some((c) => c.key === "cited"));
    assert.ok(checks.some((c) => c.key === "grounded"), sample.id);
    assert.ok(checks.every((c) => c.ok), sample.id);
    for (const check of checks) assert.ok(TEXT.pt[check.key] && TEXT.en[check.key]);
  }
  for (const sample of recording.samples.filter((s) => s.response.kind !== "generated")) {
    assert.equal(sample.response.text, null);
  }
});

test("the recording keeps counts of the model's work, never an unsupported claim's text", () => {
  for (const sample of recording.samples.filter((s) => s.answer)) {
    const a = sample.answer;
    assert.ok(a.tokens.input > 0 && a.tokens.output > 0);
    if (a.grounding) {
      assert.deepEqual(Object.keys(a.grounding).sort(), ["answers", "careful", "ok", "unsupported"]);
      assert.equal(typeof a.grounding.unsupported, "number");
    }
  }
});

test("a question refused by the rules never calls the embedding model", () => {
  for (const id of ["a001", "a005"]) {
    const sample = byId[id];
    assert.equal(sample.response.kind, "refused");
    assert.equal(gateChecks(sample)[0].passed, false);
    assert.equal(stepRows(sample).find((r) => r.step === "embed").ran, false);
    assert.equal(passageRows(sample).length, 0);
  }
});

test("the gate checks explain the off-topic refusal", () => {
  const checks = gateChecks(byId.o001);
  assert.deepEqual(checks.map((c) => c.check), ["rules", "relevance", "topic"]);
  assert.equal(checks[0].passed, true);
  assert.equal(checks.at(-1).passed, false);
  assert.equal(byId.o001.response.kind, "refused");
});

test("samples past the gate show their sources as the top passages", () => {
  for (const id of ["q001", "q009", "q043", "q084"]) {
    const sample = byId[id];
    assert.ok(gateChecks(sample).every((c) => c.passed));
    const shown = passageRows(sample).filter((p) => p.shown).map((p) => p.id);
    assert.deepEqual(shown, sample.response.shown);
    assert.deepEqual(passageRows(sample).map((p) => p.meaning), passageRows(sample).map((_, i) => i + 1));
    const found = expectedShown(sample);
    assert.ok(found.found >= 1 && found.found <= found.total);
  }
});

test("the recording carries labels and scores, never passage text or links", () => {
  for (const sample of recording.samples) {
    for (const p of sample.passages ?? []) {
      assert.deepEqual(Object.keys(p).sort(), ["fusion", "id", "keywords", "label", "meaning", "score", "shown"]);
    }
  }
});

test("the eval table marks only the deployed variant", () => {
  const rows = evalRows(recording.evals);
  assert.equal(rows.filter((r) => r.deployed).length, 1);
  assert.ok(rows.every((r) => r.recall5 >= 0 && r.recall5 <= 1));
});

test("the answer eval reads as a rate with its interval", () => {
  const pt = answerEval(recording.evals, "pt");
  const en = answerEval(recording.evals, "en");
  assert.equal(pt.rate, rate(pt.wrong / pt.answers, "pt"));
  assert.match(pt.rate, /^\d+,\d%$/);
  assert.match(en.low, /^\d+\.\d%$/);
  assert.ok(pt.plain_wrong + pt.adversarial_wrong === pt.wrong);
  assert.ok(pt.plain + pt.adversarial === pt.answers);
});

test("small helpers", () => {
  assert.equal(rate(0.021, "pt"), "2,1%");
  assert.equal(rate(0.021, "en"), "2.1%");
  assert.equal(fill("{a} de {b}", { a: 1, b: 2 }), "1 de 2");
  assert.equal(formatMs(null), null);
  assert.equal(formatMs(0.04), "0.04 ms");
  assert.equal(formatMs(422.57), "423 ms");
  assert.equal(questionText(byId.q001, "pt"), byId.q001.question);
  assert.notEqual(questionText(byId.q001, "en"), byId.q001.question);
});
