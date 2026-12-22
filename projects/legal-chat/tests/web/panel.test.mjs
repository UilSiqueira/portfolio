// The panel's numbers (src/legal_chat/web/admin/panel.js).
import { test } from "node:test";
import assert from "node:assert/strict";
import { breakdown, dailyRows, limited, money, refLabel, total } from "../../src/legal_chat/web/admin/panel.js";

const agent = [
  { day: "2026-12-22", visitors: 2, messages: 5, scenario_maria_regret: 2, scenario_free: 1, ref_linkedin_com: 2, spend_usd: 0.004 },
  { day: "2026-12-21", visitors: 1, messages: 2, scenario_maria_regret: 1, ref_direct: 1, spend_usd: 0.001 },
];

test("totals add each counter over the days, missing as zero", () => {
  assert.deepEqual(total(agent, ["visitors", "messages", "recorded"]), { visitors: 3, messages: 7, recorded: 0 });
  assert.deepEqual(total(null, ["visitors"]), { visitors: 0 });
});

test("a breakdown sums one family of counters, largest first", () => {
  assert.deepEqual(breakdown(agent, "scenario_"), [["maria_regret", 3], ["free", 1]]);
  assert.deepEqual(breakdown(agent, "ref_").map(([n]) => refLabel(n)), ["linkedin.com", "direto / sem origem"]);
});

test("daily rows join the site, the chat and the agent, newest first, empty days out", () => {
  const rows = dailyRows({
    visits: [{ day: "2026-12-20", requests: 0 }, { day: "2026-12-21", requests: 9 }, { day: "2026-12-22", requests: 4 }],
    chat: [{ day: "2026-12-22", questions: 3 }],
    agent,
  });
  assert.deepEqual(rows.map((r) => r.day), ["2026-12-22", "2026-12-21"]);
  assert.equal(rows[0].site, 4);
  assert.equal(rows[0].chat.questions, 3);
  assert.equal(rows[1].agent.messages, 2);
  assert.deepEqual(dailyRows({ visits: null, chat: null, agent: null }), []);
});

test("limits and money", () => {
  assert.equal(limited({ reason_visitor_limit: 2, reason_daily_cap: 1 }), 3);
  assert.equal(limited({}), 0);
  assert.equal(money(0.0065), "US$ 0.0065");
  assert.equal(refLabel("other"), "outro");
});
