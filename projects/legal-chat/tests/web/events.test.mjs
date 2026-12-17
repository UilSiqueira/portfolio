// The streamed answer's reader: lines split across reads, events in order, errors.
import assert from "node:assert/strict";
import { test } from "node:test";

import { parseEvent, readStream, reduce, splitLines } from "../../src/legal_chat/web/events.js";

function body(pieces) {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const piece of pieces) controller.enqueue(encoder.encode(piece));
      controller.close();
    },
  });
}

test("lines are split only where they end", () => {
  assert.deepEqual(splitLines("", '{"a":1}\n{"b"'), { lines: ['{"a":1}'], rest: '{"b"' });
  assert.deepEqual(splitLines('{"b"', ':2}\n'), { lines: ['{"b":2}'], rest: "" });
});

test("anything unreadable is an error", () => {
  assert.deepEqual(parseEvent("{not json"), { type: "error" });
  assert.deepEqual(parseEvent("[1]"), { type: "error" });
  assert.equal(parseEvent('{"type":"part","text":"x"}').text, "x");
});

test("parts add up and the end carries the reply", () => {
  let state = { text: "", end: null, failed: false };
  state = reduce(state, { type: "part", text: "Uma. " });
  state = reduce(state, { type: "part", text: "Duas." });
  state = reduce(state, { type: "end", kind: "generated" });
  assert.equal(state.text, "Uma. Duas.");
  assert.equal(state.end.kind, "generated");
});

test("a stream read in odd pieces gives each part in order", async () => {
  const seen = [];
  const state = await readStream(
    body(['{"type":"part","te', 'xt":"Uma. "}\n{"type":"part","text":"Duas."}\n{"type":"e',
          'nd","kind":"generated","text":"Uma. Duas."}']),
    (s) => seen.push(s.text),
  );
  assert.deepEqual(seen, ["Uma. ", "Uma. Duas.", "Uma. Duas."]);
  assert.equal(state.end.text, "Uma. Duas.");
  assert.equal(state.failed, false);
});

test("a stream that stops before its end is a failure", async () => {
  const state = await readStream(body(['{"type":"part","text":"Uma."}\n']), () => {});
  assert.equal(state.failed, true);
});

test("an error line is a failure", async () => {
  const state = await readStream(body(['{"type":"error"}\n']), () => {});
  assert.equal(state.failed, true);
});

test("multi-byte characters split across reads survive", async () => {
  const bytes = new TextEncoder().encode('{"type":"part","text":"prevê"}\n{"type":"end"}\n');
  const cut = bytes.indexOf(0xc3) + 1; // inside "ê"
  const stream = new ReadableStream({
    start(controller) {
      controller.enqueue(bytes.slice(0, cut));
      controller.enqueue(bytes.slice(cut));
      controller.close();
    },
  });
  const state = await readStream(stream, () => {});
  assert.equal(state.text, "prevê");
});
