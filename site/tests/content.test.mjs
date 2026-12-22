// The landing page's content and logic (node --test, no packages).
import assert from "node:assert/strict";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { test } from "node:test";
import * as C from "../content.js";

const root = new URL("../../", import.meta.url);
const json = (path) => JSON.parse(readFileSync(new URL(path, root)));

test("/ai and /systems open the page on one track; anything else shows both", () => {
  assert.equal(C.trackFromPath("/ai"), "ai");
  assert.equal(C.trackFromPath("/systems/"), "systems");
  assert.equal(C.trackFromPath("/"), "all");
  assert.equal(C.trackFromPath("/demos/kafka/"), "all");
  assert.deepEqual(C.visible(C.PROJECTS, "ai").map((p) => p.id), ["chat", "agent"]);
  assert.deepEqual(C.visible(C.PROJECTS, "systems").map((p) => p.id), ["kafka", "redis"]);
  assert.equal(C.visible(C.PROJECTS, "all").length, C.PROJECTS.length);
});

test("links: demos in the page's language, the chat only once its address is known", () => {
  const chat = C.PROJECTS.find((p) => p.id === "chat");
  const [open, inside] = chat.links;
  assert.equal(C.linkHref(open, "en", {}), null);
  assert.equal(C.linkHref(open, "en", { chat_url: "https://x.example/" }), "https://x.example/?lang=en");
  assert.equal(C.linkHref(inside, "pt", { chat_url: "https://x.example" }), "https://x.example/demos/chat?lang=pt");
  const agent = C.PROJECTS.find((p) => p.id === "agent").links[0];
  assert.equal(C.linkHref(agent, "pt", { chat_url: "https://x.example/" }), null);
  assert.equal(C.linkHref(agent, "en", { agent_url: "https://a.example" }), "https://a.example/?lang=en");
  assert.equal(C.linkHref(agent, "en", { agent_url: "javascript:alert(1)" }), null);
  const kafka = C.PROJECTS.find((p) => p.id === "kafka");
  assert.equal(C.linkHref(kafka.links[0], "pt"), "/demos/kafka/?lang=pt");
  for (const project of C.PROJECTS) {
    for (const link of project.links) {
      if (link.href) assert.ok(link.href.startsWith(`${C.REPO}/`), link.href);
    }
  }
});

test("links into the repository point at files and folders that exist", () => {
  const paths = [...C.PROJECTS.flatMap((p) => p.links), ...C.PRACTICES]
    .map((l) => l.href).filter(Boolean)
    .map((href) => href.replace(/^.*\/(?:tree|blob)\/main\//, "").replace(/#.*$/, ""));
  for (const path of paths) assert.ok(existsSync(new URL(path, root)), path);
});

test("every text exists in both languages, with the same shape", () => {
  const shape = (node) => (typeof node === "string" ? "s" : Array.isArray(node) ? node.map(shape)
    : Object.fromEntries(Object.entries(node).map(([k, v]) => [k, shape(v)])));
  assert.deepEqual(shape(C.TEXT.pt), shape(C.TEXT.en));
  for (const project of C.PROJECTS) {
    for (const lang of ["pt", "en"]) {
      assert.ok(C.tr(lang, `projects.${project.id}.title`));
      assert.ok(C.tr(lang, `status.${project.status}`));
      for (const link of project.links) assert.ok(C.TEXT[lang].links[link.key], link.key);
    }
  }
});

test("the ADR count is the number of ADRs in docs/adr", () => {
  const adrs = readdirSync(new URL("docs/adr/", root)).filter((f) => /^\d{4}-.*\.md$/.test(f));
  assert.equal(C.ADRS, adrs.length);
});

test("the numbers on the cards match the recordings the replays play", () => {
  const kafka = json("projects/payments-kafka/src/payments/web/kafka/sample-run.json");
  assert.equal(kafka.run.orders, 600);
  assert.equal(kafka.run.scoreboard.stripe.orders_charged_twice, 0);
  assert.ok(kafka.events.some((e) => e.kind === "zone_down"));
  // "every order checked": every order settled and every check of the scoreboard passed
  assert.equal(kafka.run.scoreboard.orders.settled, kafka.run.orders);
  assert.ok(kafka.run.scoreboard.passed && Object.values(kafka.run.scoreboard.checks).every(Boolean));
  assert.equal(C.TEXT.en.projects.kafka.facts[0], "A zone taken down mid-peak: 0 double charges, every order checked");

  const redis = json("projects/redis-cluster/src/rcluster/web/redis/sample-run.json");
  const board = redis.run.scoreboard;
  assert.equal(board.writes.lost_confirmed, 0);
  assert.equal(board.database.peak_in_flight, 4);
  assert.ok(Math.abs(board.outage_seconds.B - 8) < 1, "failover in about 8 s");
  const move = redis.run.events.find((e) => e.kind === "reshard");
  assert.equal(move.last - move.first + 1, 1000);
});

test("the contact is shown only if it looks like an email address", () => {
  assert.equal(C.contactAddress({ contact: " someone@example.com " }), "someone@example.com");
  for (const bad of ["", "javascript:alert(1)", "a@b", "x@y.com?subject=<b>", 42, null]) {
    assert.equal(C.contactAddress({ contact: bad }), null, String(bad));
  }
  assert.equal(C.contactAddress(), null);
});

test("the emergency stop finds the distribution by the comment main.tf gives it", () => {
  const read = (path) => readFileSync(new URL(path, root), "utf8");
  const comment = /comment\s+=\s+"(Portfolio:[^"]+)"/.exec(read("infra/site/main.tf"))[1];
  assert.ok(read("infra/site/emergency-stop.sh").includes(`COMMENT="${comment}"`));
});

test("every page loads the same theme script, and the deploy ships it", () => {
  const read = (path) => readFileSync(new URL(path, root), "utf8");
  const pages = ["site", "projects/payments-kafka/src/payments/web/kafka",
    "projects/redis-cluster/src/rcluster/web/redis"];
  const copies = pages.map((dir) => read(`${dir}/theme.js`));
  for (const copy of copies) assert.equal(copy, copies[0]);
  for (const dir of pages) assert.match(read(`${dir}/index.html`), /<script src="\/?theme\.js"><\/script>/);
  const deployed = read("infra/site/main.tf").match(/"theme\.js"/g) ?? [];
  assert.equal(deployed.length, pages.length);
});
