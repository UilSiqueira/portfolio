// The page's pure formatting: node --test tests/web/
import assert from "node:assert/strict";
import test from "node:test";

import { TEXT, describe, money, orderLines, segments } from "../../src/ops_agent/web/static/format.js";

test("both languages have the same texts", () => {
  const keys = (o) => Object.keys(o).sort();
  assert.deepEqual(keys(TEXT.pt), keys(TEXT.en));
  for (const k of keys(TEXT.pt)) {
    if (typeof TEXT.pt[k] === "object") assert.deepEqual(keys(TEXT.pt[k]), keys(TEXT.en[k]), k);
  }
});

test("bold is the only markdown read, and never as HTML", () => {
  assert.deepEqual(segments("a **b** c"), [
    { bold: false, text: "a " }, { bold: true, text: "b" }, { bold: false, text: " c" },
  ]);
  assert.deepEqual(segments("2 ** 3"), [{ bold: false, text: "2 ** 3" }]);
  assert.deepEqual(segments("<b>x</b>"), [{ bold: false, text: "<b>x</b>" }]);
});

test("money in each language", () => {
  assert.equal(money(34990, "pt"), "R$ 349,90");
  assert.equal(money(34990, "en"), "R$ 349.90");
});

test("a backend decision becomes a chip and its reason", () => {
  const line = describe({
    name: "request_return", input: { order_id: "PED-1001", claim: "regret" },
    result: { backend_decision: { decision: "approved", reason: "regret_return", rule: "CDC art. 49" } },
  }, "pt");
  assert.equal(line.tool, "pedir devolução");
  assert.equal(line.args, "PED-1001 · arrependimento");
  assert.deepEqual(line.chip, { kind: "approved", text: "aprovado" });
  assert.match(line.why, /CDC art\. 49/);
});

test("a guard of the loop shows as blocked", () => {
  const line = describe({ name: "request_refund", input: {}, result: {}, blocked_by: "write_budget" }, "en");
  assert.equal(line.chip.kind, "blocked");
  assert.equal(line.why, "the limit of actions per message");
});

test("unknown codes are shown as they are", () => {
  assert.equal(describe({ name: "new_tool", input: {}, result: { error: "odd_code" } }, "en").why, "odd_code");
});

test("orders mark what the turn changed", () => {
  const before = [{ order_id: "PED-1", status: "delivered", items_pt: ["Fone"], items_en: ["Headphones"], total_cents: 100, refunds: [] }];
  const after = [{ ...before[0], status: "return_approved" }];
  const [line] = orderLines(after, "pt", before);
  assert.equal(line.changed, true);
  assert.match(line.text, /devolução aprovada/);
  assert.equal(orderLines(before, "pt", before)[0].changed, false);
});
