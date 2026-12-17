// The demo page's logic over the repository's sample recording (node --test, no packages):
// a 55 s storm in which B's top 1,000 slots moved to c1 the legacy way from about 8 s, then
// shard B's primary (b1) was killed at about 31 s.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import * as M from "../../src/rcluster/web/redis/model.js";

const rec = JSON.parse(readFileSync(new URL("../../src/rcluster/web/redis/sample-run.json", import.meta.url)));
const killedAt = M.timeline(rec).find((e) => e.kind === "kill-primary").t;
const instance = (name) => M.nodes(rec).find((n) => n.name === name).instance;

test("valueAt takes the last point at or before t, and nothing once a series stops", () => {
  const values = [[0, 1], [1, 2], [2, 3]];
  assert.equal(M.valueAt(values, -1), null);
  assert.equal(M.valueAt(values, 1.5), 2);
  assert.equal(M.valueAt(values, 10), null);
});

test("six nodes, two per AZ, named from the recording", () => {
  assert.deepEqual(M.nodes(rec).map((n) => `${n.az}/${n.name}`),
    ["az-a/a1", "az-a/a2", "az-b/b1", "az-b/b2", "az-c/c1", "az-c/c2"]);
});

test("the failover reads off the roles: b1 down, its replica c2 promoted, both back at the end", () => {
  assert.equal(M.roleAt(rec, instance("b1"), killedAt - 2), "primary");
  assert.equal(M.roleAt(rec, instance("b1"), killedAt + 3), "down");
  assert.equal(M.roleAt(rec, instance("c2"), killedAt - 2), "replica");
  assert.equal(M.roleAt(rec, instance("c2"), killedAt + 12), "primary");
  const end = rec.duration - 1;
  assert.equal(M.roleAt(rec, instance("b1"), end), "primary"); // CLUSTER FAILOVER put it back
  assert.equal(M.roleAt(rec, instance("c2"), end), "replica");
  const b1 = M.roleSegments(rec, instance("b1")).map((s) => s.role);
  assert.deepEqual(b1.filter((r, i) => r !== b1[i - 1]).slice(0, 2), ["primary", "down"]);
  for (const name of ["a1", "c1"]) {
    assert.ok(M.roleSegments(rec, instance(name)).every((s) => s.role !== "down"), name);
  }
});

test("the tiles: everything up before the kill, five nodes and database reads after it", () => {
  const before = M.tiles(rec, killedAt - 2);
  assert.equal(before.nodesUp, 6);
  assert.ok(before.cacheShare > 0.5, before.cacheShare);
  const during = M.tiles(rec, killedAt + 5);
  assert.equal(during.nodesUp, 5);
  assert.ok(during.toDatabase > before.toDatabase, [before.toDatabase, during.toDatabase]);
  assert.ok(during.dbPeak <= during.dbCap, "the bulkhead held");
});

test("shard B nearly stops taking writes after the kill, A and C do not", () => {
  const at = (shard, t) => M.valueAt(M.shardWrites(rec, shard), t);
  for (const shard of M.SHARDS) assert.ok(at(shard, killedAt - 2) > 0, shard);
  // Rates over 5 s: 6 s after the kill, only writes made after it count. B's keys that
  // moved to c1 still take some, between the waits of B's writers on the dead primary.
  assert.ok(at("B", killedAt + 6) < at("B", killedAt - 2) / 10, at("B", killedAt + 6));
  assert.ok(at("A", killedAt + 6) > 0 && at("C", killedAt + 6) > 0);
});

test("the slots: 1,000 move from b1 to c1, and c2 takes b1's rest when b1 dies", () => {
  const moveAt = M.timeline(rec).find((e) => e.kind === "reshard").t;
  const doneAt = M.timeline(rec).find((e) => e.kind === "reshard_done").t;
  const slots = Object.fromEntries(M.slotLines(rec).map((l) => [l.name, l.values]));
  assert.deepEqual(Object.keys(slots), ["a1", "b1", "c1", "c2"]); // replicas never served
  assert.deepEqual(["b1", "c1"].map((n) => M.valueAt(slots[n], moveAt - 1)), [5461, 5461]);
  assert.deepEqual(["b1", "c1"].map((n) => M.valueAt(slots[n], doneAt + 2)), [4461, 6461]);
  assert.deepEqual(["b1", "c2"].map((n) => M.valueAt(slots[n], killedAt + 12)), [0, 4461]);
  assert.ok(M.resharding(rec, moveAt + 1) && !M.resharding(rec, doneAt + 1));
  // The legacy move sends ASK while it runs; none before it.
  const asks = M.merged(M.series(rec, "redirects", { kind: "ask" }));
  assert.ok(asks.some(([t, v]) => t > moveAt && t <= doneAt + 5 && v > 1));
  assert.ok(asks.every(([t, v]) => t > moveAt || v === 0));
  assert.ok(rec.run.scoreboard.redirects.B.ask > 0);
});

test("the milestones are in order and the scoreboard passed", () => {
  const kinds = M.timeline(rec).filter((e) => M.MILESTONES.includes(e.kind)).map((e) => e.kind);
  assert.deepEqual(kinds, ["run_started", "reshard", "reshard_done", "kill-primary", "load_ended",
    "restored", "run_ended"]);
  assert.ok(M.isFinished(rec) && rec.run.scoreboard.passed);
});

test("every check of the storm has a sentence in both languages", () => {
  for (const check of Object.keys(rec.run.scoreboard.checks)) {
    for (const lang of ["pt", "en"]) {
      const text = M.checkText(lang, check);
      assert.ok(lang === "en" || text !== check, `${lang}: ${check}`);
    }
  }
  assert.equal(M.checkText("pt", "the database never had more than 7 reads at once"),
    "o banco nunca teve mais de 7 leituras ao mesmo tempo");
});

test("both languages have the same keys", () => {
  const keys = (table, prefix = "") => Object.entries(table).flatMap(([k, v]) =>
    v && typeof v === "object" && !Array.isArray(v) ? keys(v, `${prefix}${k}.`) : [`${prefix}${k}`]);
  assert.deepEqual(keys(M.TEXT.pt).sort(), keys(M.TEXT.en).sort());
  assert.equal(M.tr("pt", "events.zone-down", { zone: M.zoneName("az-b") }), "AZ-b fora");
});

test("numbers and outages read in the page's language", () => {
  M.useLanguage("pt");
  assert.equal(M.format(14335), "14.335");
  assert.equal(M.outages({ outage_seconds: { A: 0.1, B: 8.3, C: 0.6 } }, (n) => `${M.format(n, 1)} s`),
    "B: 8,3 s, C: 0,6 s");
  M.useLanguage("en");
  assert.equal(M.format(14335), "14,335");
  assert.equal(M.outages({ outage_seconds: { A: 0.1 } }, String), "–");
});

// The story told over the recording.

test("the story has one chapter per milestone, with numbers read from the recording", () => {
  const list = M.chapters(rec);
  assert.deepEqual(list.map((c) => c.id), ["storm", "reshard_legacy", "kill", "score"]);
  const by = Object.fromEntries(list.map((c) => [c.id, c]));
  assert.deepEqual(by.storm.vars, { seconds: 60, cap: 4 });
  assert.deepEqual(by.storm.skip, [], "this run used WAIT 1: the sentence about it stays");
  const move = by.reshard_legacy.vars;
  assert.equal(move.count, 1000);
  assert.equal(move.keys, 39);
  assert.ok(move.ask > 0 && move.moved > 0);
  assert.equal(move.lost, 0);
  const kill = by.kill.vars;
  assert.equal(kill.node, "b1");
  assert.equal(kill.shard, "B");
  assert.equal(kill.promoted, "c2", "B's replica lives in az-c");
  assert.ok(kill.failover >= 5 && kill.failover <= 12, "node timeout of 5 s, then the election");
  assert.equal(kill.outage, 7.9);
  assert.equal(by.score.vars.lostConfirmed, 0);
  assert.equal(by.score.vars.peak, 4);
});

test("every chapter has its text in both languages, with every placeholder filled", () => {
  for (const chapter of M.chapters(rec)) {
    for (const lang of ["pt", "en"]) {
      for (const field of ["title", "problem", "cause", "solution", "solution2"]) {
        const raw = M.TEXT[lang].story[chapter.id][field];
        if (field === "solution2" && (!raw || (chapter.skip || []).includes(field))) continue;
        assert.ok(raw, `${lang} ${chapter.id}.${field}`);
        for (const [, name] of raw.matchAll(/\{(\w+)\}/g)) {
          assert.ok(chapter.vars[name] !== null && chapter.vars[name] !== undefined,
            `${lang} ${chapter.id}.${field}: {${name}}`);
        }
      }
    }
  }
});

test("chapters exist for every fault, placement and reshard outcome, in both languages", () => {
  const ids = ["storm", "reshard_legacy", "reshard_atomic", "reshard_failed", "kill", "partition", "zone",
    "zone_wrong", "score", "score_failed"];
  for (const lang of ["pt", "en"]) {
    assert.deepEqual(Object.keys(M.TEXT[lang].story).sort(), [...ids].sort());
    const used = new Set();
    for (const chapter of Object.values(M.TEXT[lang].story)) {
      for (const text of Object.values(chapter)) for (const part of M.terms(text, lang)) if (part.term) used.add(part.term);
    }
    for (const term of used) assert.ok(M.TEXT.pt.glossary[term]?.text && M.TEXT.en.glossary[term]?.text, term);
    assert.deepEqual(Object.keys(M.TEXT[lang].help).sort(),
      ["latency", "nodes", "reads", "redirects", "score", "slots", "writes"]);
  }
});

test("a zone lost with the wrong placement tells that story, and a run without WAIT drops its sentence", () => {
  const events = [{ t: 0.1, kind: "run_started", seconds: 30, wait: false }, { t: 10, kind: "zone-down", az: "az-b" }];
  const wrong = { ...rec, run: { ...rec.run, placement: "wrong", wait: false, events, scoreboard: null } };
  const list = M.chapters(wrong);
  assert.deepEqual(list.map((c) => c.id), ["storm", "zone_wrong"]);
  assert.deepEqual(list[0].skip, ["solution2"]);
  assert.equal(list[1].vars.zone, "AZ-b");
});

test("the playhead stops at the first chapter it crosses", () => {
  const list = M.chapters(rec);
  const kill = list.find((c) => c.id === "kill");
  assert.equal(M.crossed(list, kill.t - 1, kill.t + 1), kill);
  assert.equal(M.crossed(list, kill.t, kill.t + 1), null);
  assert.equal(M.crossed(list, 0, 1000).id, "reshard_legacy");
  assert.equal(M.chapterAt(list, kill.t), list.indexOf(kill));
});
