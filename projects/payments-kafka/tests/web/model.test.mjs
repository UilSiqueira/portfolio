// The demo page's logic over the repository's sample recording (node --test, no packages).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import * as M from "../../src/payments/web/kafka/model.js";

const rec = JSON.parse(readFileSync(new URL("../../src/payments/web/kafka/sample-run.json", import.meta.url)));

test("valueAt takes the last point at or before t, and nothing once a series stops", () => {
  const values = [[0, 1], [1, 2], [2, 3]];
  assert.equal(M.valueAt(values, -1), null);
  assert.equal(M.valueAt(values, 1.5), 2);
  assert.equal(M.valueAt(values, 2), 3);
  assert.equal(M.valueAt(values, 10), null); // stale: the series ended at 2 s
});

test("consumers are named in the order they first owned a partition", () => {
  const names = M.consumerNames(rec);
  const first = [...names.values()][0];
  assert.deepEqual(first, { name: "C1", slot: 1 });
  assert.ok(names.size >= 7, "6 after scaling, plus the replacement of the killed one");
  for (const { slot } of names.values()) assert.ok(slot === null || (slot >= 1 && slot <= M.SLOTS));
});

test("one consumer owns every partition at the start, six after scaling", () => {
  const names = M.consumerNames(rec);
  const parts = M.partitions(rec);
  assert.deepEqual(parts, ["0", "1", "2", "3", "4", "5"]);
  const scaled = M.timeline(rec).find((e) => e.kind === "scaled").t;
  const early = new Set(parts.map((p) => M.ownerAt(rec, p, 5)));
  const late = new Set(parts.map((p) => M.ownerAt(rec, p, scaled + 30)));
  assert.equal(early.size, 1);
  assert.equal(names.get([...early][0]).name, "C1");
  assert.equal(late.size, 6);
});

test("the timeline has the run's milestones in order", () => {
  const kinds = M.timeline(rec).filter((e) => M.MILESTONES.includes(e.kind)).map((e) => e.kind);
  assert.deepEqual(kinds, ["run_started", "zone_down", "scaled", "killed", "load_ended", "zone_up",
    "run_ended"]);
});

test("the tiles at the end: queue drained, brokers up, scoreboard passed", () => {
  const end = M.tiles(rec, rec.duration);
  assert.equal(end.paymentLag, 0);
  assert.equal(end.brokersUp, 3);
  assert.equal(end.brokersTotal, 3);
  assert.ok(M.isFinished(rec));
  assert.equal(rec.run.scoreboard.passed, true);
  const peak = Math.max(...M.series(rec, "lag_by_group", { group: "payment" })[0].values.map((p) => p[1]));
  assert.ok(peak > 100, "the burst built a queue");
});

test("both languages have the same texts, and every scoreboard check is translated", () => {
  const keys = (node, prefix = "") => Object.entries(node).flatMap(([k, v]) =>
    typeof v === "object" ? keys(v, `${prefix}${k}.`) : [`${prefix}${k}`]).sort();
  assert.deepEqual(keys(M.TEXT.pt), keys(M.TEXT.en));
  for (const check of Object.keys(rec.run.scoreboard.checks)) {
    assert.notEqual(M.tr("pt", `checks.${check}`), `checks.${check}`);
  }
  for (const step of M.STEPS) assert.ok(M.TEXT.pt.steps[step] && M.TEXT.en.steps[step]);
  assert.equal(M.tr("en", "events.scaled", { n: 6 }), "6 consumers");
  assert.equal(M.tr("en", "failedStart", { why: "busy" }), "Could not start: busy");
});

test("axes end on a round number", () => {
  assert.deepEqual([0, 0.7, 3, 7, 12, 430].map(M.niceMax), [1, 1, 5, 10, 20, 500]);
});

test("zones read as AZ-x, and an event without one reads as nothing", () => {
  assert.equal(M.zoneName("az-b"), "AZ-b");
  assert.equal(M.zoneName(undefined), "");
  assert.equal(M.tr("en", "events.zone_down", { zone: M.zoneName("az-b") }), "AZ-b down");
  assert.equal(M.tr("pt", "zoneDown", { zone: "AZ-b" }), "Derrubar a AZ-b");
});

// The story told over the recording.

test("the story has one chapter per milestone, with numbers read from the recording", () => {
  const list = M.chapters(rec);
  assert.deepEqual(list.map((c) => c.id),
    ["burst", "zone_down", "scaled", "killed", "load_ended", "zone_up", "run_ended"]);
  const by = Object.fromEntries(list.map((c) => [c.id, c]));
  assert.deepEqual(by.burst.vars, { orders: 600, seconds: 60, rate: 10 });
  assert.equal(by.zone_down.vars.zone, "AZ-b");
  assert.equal(by.zone_down.vars.isr, 2, "the lowest ISR while the zone is down, not the reading before it shrinks");
  assert.equal(by.zone_down.vars.replicas, 3);
  assert.equal(by.scaled.vars.n, 6);
  assert.equal(by.scaled.vars.partitions, 6);
  assert.ok(by.scaled.vars.pause > 0 && by.scaled.vars.pause < 5, "until the first new owner, not the later kill");
  assert.equal(by.killed.vars.p, 5);
  assert.equal(by.killed.vars.from, "C1");
  assert.notEqual(by.killed.vars.to, "C1");
  assert.ok(by.killed.vars.gap > 0 && by.killed.vars.gap < 5);
  assert.ok(by.load_ended.vars.peak > by.scaled.vars.lag);
  assert.ok(by.load_ended.vars.drain > 0);
  assert.equal(by.zone_up.vars.replicas, 3);
  assert.ok(by.zone_up.vars.back > 0);
  assert.equal(by.run_ended.vars.twice, 0);
  assert.equal(by.run_ended.vars.charged, 588);
});

test("every chapter has its text in both languages, with every placeholder filled", () => {
  for (const chapter of M.chapters(rec)) {
    for (const lang of ["pt", "en"]) {
      for (const field of ["title", "problem", "cause", "solution"]) {
        const key = `story.${chapter.id}.${field}`;
        const raw = M.TEXT[lang].story[chapter.id][field];
        assert.ok(raw, `${lang} ${key}`);
        for (const [, name] of raw.matchAll(/\{(\w+)\}/g)) {
          assert.ok(chapter.vars[name] !== null && chapter.vars[name] !== undefined, `${lang} ${key}: {${name}}`);
        }
        assert.ok(!M.tr(lang, key, chapter.vars).includes("{"), `${lang} ${key}`);
      }
    }
  }
});

test("every glossary term used in the story is defined in both languages", () => {
  for (const lang of ["pt", "en"]) {
    const used = new Set();
    for (const chapter of Object.values(M.TEXT[lang].story)) {
      for (const text of Object.values(chapter)) {
        for (const part of M.terms(text, lang)) if (part.term) used.add(part.term);
      }
    }
    assert.ok(used.size > 10);
    for (const term of used) {
      assert.ok(M.TEXT.pt.glossary[term]?.text && M.TEXT.en.glossary[term]?.text, `${term}`);
    }
    assert.deepEqual(Object.keys(M.TEXT[lang].help).sort(),
      ["azs", "charge", "flow", "groups", "lanes", "score", "steps"]);
  }
});

test("terms splits marked text and falls back to the glossary's name", () => {
  assert.deepEqual(M.terms("a [[lag]] b [[isr|ISR here]].", "en"), [
    { text: "a " }, { term: "lag", text: "lag" }, { text: " b " }, { term: "isr", text: "ISR here" }, { text: "." },
  ]);
  assert.deepEqual(M.terms("plain", "pt"), [{ text: "plain" }]);
});

test("the playhead stops at the first chapter it crosses, and a chapter's own start is not crossed again", () => {
  const list = M.chapters(rec);
  const down = list.find((c) => c.id === "zone_down");
  assert.equal(M.crossed(list, down.t - 1, down.t + 1), down);
  assert.equal(M.crossed(list, down.t, down.t + 1), null, "playing on from a chapter does not stop at once");
  assert.equal(M.crossed(list, 0, 200).id, "zone_down", "the first one crossed, even on a big jump");
  assert.equal(M.chapterAt(list, 0), 0);
  assert.equal(M.chapterAt(list, down.t), 1);
  assert.equal(M.chapterAt(list, 1e9), list.length - 1);
});

test("a recording without events still has its opening chapter", () => {
  const bare = { ...rec, events: [], run: { ...rec.run, scoreboard: null } };
  assert.deepEqual(M.chapters(bare).map((c) => c.id), ["burst"]);
});

test("numbers in the text follow the page's language", () => {
  assert.equal(M.tr("pt", "story.killed.solution", { p: 5, to: "C7", gap: 1.3 }).includes("1,3 s"), true);
  assert.equal(M.tr("en", "story.killed.solution", { p: 5, to: "C7", gap: 1.3 }).includes("1.3 s"), true);
  assert.equal(M.tr("pt", "seconds", { n: 1200 }), "1.200 s");
});
