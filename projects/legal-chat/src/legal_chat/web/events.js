// The streamed answer (POST /api/ask/stream, ADR-0020): NDJSON lines, one "part" per checked
// part of the answer, then "end" with the whole reply, or "error". No DOM here, so
// node --test checks it (tests/web/events.test.mjs).

// Splits what arrived into whole lines; the unfinished tail waits for the next read.
export function splitLines(rest, text) {
  const all = rest + text;
  const lines = all.split("\n");
  return { lines: lines.slice(0, -1).filter((line) => line.trim()), rest: lines.at(-1) };
}

// One line as an event; anything unreadable counts as an error.
export function parseEvent(line) {
  try {
    const event = JSON.parse(line);
    return event && typeof event.type === "string" ? event : { type: "error" };
  } catch {
    return { type: "error" };
  }
}

// What the page shows so far: the parts in order, and the final reply once it arrives.
export function reduce(state, event) {
  if (event.type === "part") return { ...state, text: state.text + event.text };
  if (event.type === "end") return { ...state, end: event };
  return { ...state, failed: true };
}

// Reads a fetch body to the end, calling `show` with the state after each event.
export async function readStream(body, show) {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let state = { text: "", end: null, failed: false };
  let rest = "";
  for (;;) {
    const { value, done } = await reader.read();
    const split = splitLines(rest, decoder.decode(value ?? new Uint8Array(), { stream: !done }));
    rest = split.rest;
    for (const line of done && rest.trim() ? [...split.lines, rest] : split.lines) {
      state = reduce(state, parseEvent(line));
      show(state);
    }
    if (done) break;
  }
  if (!state.end) state = { ...state, failed: true };
  return state;
}
