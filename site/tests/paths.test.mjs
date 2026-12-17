// The CloudFront Function that gives the private bucket clean addresses (infra/site/paths.js).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const code = readFileSync(new URL("../../infra/site/paths.js", import.meta.url), "utf8");
const handler = new Function(`${code}; return handler;`)();
const run = (uri, querystring = {}) => handler({ request: { uri, querystring } });

test("folders serve their index.html", () => {
  assert.equal(run("/").uri, "/index.html");
  assert.equal(run("/demos/kafka/").uri, "/demos/kafka/index.html");
  assert.equal(run("/demos/redis/model.js").uri, "/demos/redis/model.js");
});

test("the track paths serve the landing page", () => {
  for (const uri of ["/ai", "/ai/", "/systems", "/systems/"]) assert.equal(run(uri).uri, "/index.html");
});

test("a demo folder without its slash redirects, keeping the query", () => {
  const answer = run("/demos/kafka", { lang: { value: "en" }, chapter: { value: "3" } });
  assert.equal(answer.statusCode, 301);
  assert.equal(answer.headers.location.value, "/demos/kafka/?lang=en&chapter=3");
  assert.equal(run("/demos/redis").headers.location.value, "/demos/redis/");
});
