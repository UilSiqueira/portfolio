// The "Traffic storm" page: plays a recorded run (no server needed) or follows a live one.
// Both arrive in recording.py's format, so one renderer draws them. Every value written
// to the page goes through textContent or an SVG attribute, never through innerHTML.
import * as M from "./model.js";

const $ = (id) => document.getElementById(id);
const SVG = "http://www.w3.org/2000/svg";
const SECONDS = 60;
const POLL_MS = 2000;
const SHARD = "B"; // the shard the fault buttons break (its primary lives in az-b)
const ZONE = "az-b";
const OUTCOME_SLOT = { cache: 1, database: 2, fallback: 3, shed: 8, limited: 0 };
const REDIRECT_SLOT = { ask: 4, moved: 1, tryagain: 8 };
const ROLE_FILL = { primary: "var(--s1)", replica: "var(--s3)", alone: "url(#hatch)", down: "var(--critical)" };

const asked = new URLSearchParams(location.search).get("lang"); // ?lang=en: a link in English
const state = {
  lang: (asked || localStorage.getItem("lang") || navigator.language || "pt").startsWith("pt") ? "pt" : "en",
  rec: null, t: 0, playing: false, mode: "loading",
  api: false, status: null, follow: true, timer: null, frame: 0,
  chapters: [], shown: null, // the chapter on screen, and its language: redrawn when either changes
};
const CARD = { nodes: "chartNodes", reads: "chartReads", writes: "chartWrites", latency: "chartLatency",
  slots: "chartSlots", redirects: "chartRedirects", score: "scoreTitle", tiles: "tilesName" };
const tr = (key, vars) => M.tr(state.lang, key, vars);
const color = (slot) => `var(--s${slot ?? 0})`;

function svgEl(tag, attrs = {}, parent = null, text = null) {
  const node = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  if (text !== null) node.textContent = text;
  if (parent) parent.appendChild(node);
  return node;
}

function htmlEl(tag, attrs = {}, parent = null, text = null) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  if (text !== null) node.textContent = text;
  if (parent) parent.appendChild(node);
  return node;
}

async function getJSON(url, options = {}) {
  const answer = await fetch(url, { cache: "no-store", ...options });
  const body = await answer.json().catch(() => ({}));
  if (!answer.ok) {
    throw Object.assign(new Error(body.error || answer.status), { status: answer.status, api: Boolean(body.error) });
  }
  return body;
}

// Loading: a live run if one is going, else the newest good recording, else the sample.

async function boot() {
  applyLanguage();
  let status = null;
  try {
    status = await getJSON("/demo/runs/current");
    state.api = true;
  } catch (error) {
    // Only our API answers 404 with a JSON error ("no run yet"); a static host (S3) answers
    // 403 or 404 with no such body, and then the page is replay only.
    state.api = error.status === 404 && error.api;
  }
  $("live").hidden = !state.api;
  if (status && status.state !== "done") return followLive();
  state.status = status;
  await loadReplay();
}

async function loadReplay() {
  try {
    if (!state.api) throw new Error("static page");
    useRecording(await getJSON("/demo/recordings/latest"), "replay");
  } catch {
    try {
      useRecording(await getJSON("sample-run.json"), "sample");
    } catch {
      $("mode").textContent = tr("noRecording");
      return;
    }
  }
  // A link to one moment: #t=25, or ?chapter=3 for a chapter of the story.
  const linked = /^#t=(\d+(?:\.\d+)?)$/.exec(location.hash);
  const wanted = Number(new URLSearchParams(location.search).get("chapter"));
  const chapter = Number.isInteger(wanted) ? state.chapters[wanted - 1] : null;
  state.t = linked ? Math.min(Number(linked[1]), state.rec.duration) : chapter ? chapter.t : 0;
  render();
}

function useRecording(rec, mode) {
  state.rec = rec;
  state.mode = mode;
  state.chapters = M.chapters(rec);
  state.shown = null;
  drawChapterList();
  drawSource();
  $("time").max = String(Math.max(rec.duration, 1));
  drawMarks();
}

// Live mode: poll the run's status and its series; the slider follows the live edge.

function myToken(status) {
  const saved = JSON.parse(sessionStorage.getItem("storm-run") || "null");
  return saved && status && saved.run_id === status.run_id ? saved.token : null;
}

async function followLive() {
  state.mode = "live";
  state.follow = true;
  stopPlaying();
  clearInterval(state.timer);
  await poll();
  state.timer = setInterval(poll, POLL_MS);
}

async function poll() {
  try {
    state.status = await getJSON("/demo/runs/current");
    if (state.status.state !== "preparing") {
      const rec = await getJSON("/demo/runs/current/series");
      useRecording(rec, "live");
      if (state.follow) state.t = rec.duration;
    }
  } catch (error) {
    $("live-error").textContent = String(error.message);
  }
  if (state.status && state.status.state === "done" && state.rec && M.isFinished(state.rec)) {
    clearInterval(state.timer);
  }
  render();
}

async function control(action, body = {}) {
  const token = myToken(state.status);
  $("live-error").textContent = "";
  try {
    await getJSON(`/demo/runs/current/${action}`, { method: "POST", body: JSON.stringify(body),
      headers: { "Content-Type": "application/json", "X-Run-Token": token || "" } });
  } catch (error) {
    $("live-error").textContent = String(error.message);
  }
  poll();
}

async function startRun() {
  const button = $("start");
  button.disabled = true;
  button.textContent = tr("starting");
  $("live-error").textContent = "";
  try {
    const body = { seconds: SECONDS, wait: true, placement: $("placement").value };
    const run = await getJSON("/demo/runs", { method: "POST", body: JSON.stringify(body),
      headers: { "Content-Type": "application/json" } });
    sessionStorage.setItem("storm-run", JSON.stringify({ run_id: run.run_id, token: run.control_token }));
  } catch (error) {
    if (error.status !== 409) $("live-error").textContent = tr("failedStart", { why: error.message });
  }
  button.disabled = false;
  button.textContent = tr("start");
  followLive();
}

// The time control.

function stopPlaying() {
  state.playing = false;
  $("play").textContent = tr(playLabel());
}

/** "Continue" once the replay has started and not reached the end. */
function playLabel() {
  if (state.playing) return "pause";
  return state.rec && state.t > 0 && state.t < state.rec.duration - 0.01 ? "resume" : "play";
}

function togglePlay() {
  if (state.playing) return stopPlaying();
  if (!state.rec) return;
  if (state.t >= state.rec.duration - 0.01) state.t = 0;
  state.playing = true;
  state.follow = false;
  $("play").textContent = tr("pause");
  let last = performance.now();
  const step = (now) => {
    if (!state.playing) return;
    const from = state.t;
    // A frame's timestamp can be a little before the click: never step backwards.
    const elapsed = Math.max(0, now - last) / 1000;
    state.t = Math.min(state.rec.duration, state.t + elapsed * Number($("speed").value));
    last = now;
    const chapter = $("pause-at").checked && state.mode !== "live" && M.crossed(state.chapters, from, state.t);
    if (chapter) {
      state.t = chapter.t;
      stopPlaying();
      render();
      return;
    }
    render();
    if (state.t >= state.rec.duration) return stopPlaying();
    requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

function seek(t) {
  state.t = Math.max(0, Math.min(t, state.rec ? state.rec.duration : 0));
  if (!state.playing) $("play").textContent = tr(playLabel());
  state.follow = state.mode === "live" && state.rec && state.t >= state.rec.duration - 1;
  render();
}

function eventLabel(event) {
  return tr(`events.${event.kind}`, { shard: event.shard || "", zone: M.zoneName(event.az),
    method: event.method ? tr(`methods.${event.method}`) : "" });
}

function drawMarks() {
  const box = $("marks");
  box.replaceChildren();
  const rec = state.rec;
  if (!rec || !rec.duration) return;
  // Labels go on the first of three rows where they fit, measured in pixels, so they never
  // overlap at any width; one that fits nowhere becomes a dot, its text in the tooltip.
  const marks = M.timeline(rec).filter((e) => M.MILESTONES.includes(e.kind));
  const width = box.clientWidth, rows = [], gap = 6, ROWS = 3;
  for (const event of marks) {
    const label = eventLabel(event);
    const mark = htmlEl("button", { type: "button", class: "mark", title: label, "aria-label": label },
      box, label);
    const x = (Math.min(event.t, rec.duration) / rec.duration) * width;
    const place = () => Math.min(Math.max(x - mark.offsetWidth / 2, 0), Math.max(width - mark.offsetWidth, 0));
    let left = place();
    let row = rows.findIndex((right) => right + gap <= left);
    if (row < 0 && rows.length < ROWS) row = rows.push(-Infinity) - 1;
    if (row < 0) {
      mark.textContent = "•";
      mark.classList.add("dot");
      left = place();
      row = rows.indexOf(Math.min(...rows));
    }
    mark.style.left = `${left}px`;
    mark.style.top = `${row * 0.85}rem`;
    mark.style.setProperty("--tick", `${x - left}px`);
    rows[row] = left + mark.offsetWidth;
    mark.addEventListener("click", () => { stopPlaying(); seek(event.t); });
  }
  box.style.height = `${Math.max(rows.length, 1) * 0.85 + 0.75}rem`;
  box.parentElement.style.paddingBottom = `${Math.max(rows.length, 1) * 0.85 + 0.85}rem`;
}

// Drawing. Charts are redrawn from the data on every frame: a few hundred points each.

function render() {
  if (state.frame) return;
  state.frame = requestAnimationFrame(() => {
    state.frame = 0;
    draw();
  });
}

function draw() {
  const rec = state.rec;
  $("mode").textContent = { live: tr("modeLive"), replay: tr("modeReplay"), sample: tr("modeSample"),
    loading: tr("loading") }[state.mode] || "";
  drawLivePanel();
  if (!rec) return;
  const t = state.t;
  $("time").value = String(t);
  $("clock").textContent = `${tr("time")}: ${tr("seconds", { n: Math.round(t) })} / ${tr("seconds", { n: Math.round(rec.duration) })}`;
  const following = state.mode === "live" && state.status && state.status.state !== "done";
  $("play").hidden = following;
  $("speed").parentElement.hidden = following;

  const tiles = M.tiles(rec, t);
  drawTiles(tiles);
  nodeLanes($("nodes"), $("nodes-legend"), rec, t);
  lineChart($("reads"), $("reads-legend"), t, rec.duration, M.OUTCOMES.map((outcome) => ({
    label: tr(`outcomes.${outcome}`), slot: OUTCOME_SLOT[outcome],
    values: M.merged(M.series(rec, "reads", { outcome })),
  })));
  lineChart($("writes"), $("writes-legend"), t, rec.duration, [
    ...M.SHARDS.map((shard, i) => ({ label: tr("shard", { n: shard }), slot: i + 1, values: M.shardWrites(rec, shard) })),
    { label: tr("failedWrites"), slot: 8, values: M.merged(M.series(rec, "writes", { outcome: "failed" })) },
  ]);
  lineChart($("latency"), $("latency-legend"), t, rec.duration, [
    { label: "p50", slot: 1, values: ms(rec.series.read_p50) },
    { label: "p99", slot: 2, values: ms(rec.series.read_p99) },
  ], 0, " ms");
  // Each node keeps its place in the categorical order (by AZ, then name), shown or not.
  const order = M.nodes(rec).map((n) => n.instance);
  lineChart($("slots"), $("slots-legend"), t, rec.duration, M.slotLines(rec).map((line) => ({
    label: line.name, slot: order.indexOf(line.instance) + 1, values: line.values,
  })));
  lineChart($("redirects"), $("redirects-legend"), t, rec.duration, M.REDIRECTS.map((kind) => ({
    label: tr(`redirects.${kind}`), slot: REDIRECT_SLOT[kind],
    values: M.merged(M.series(rec, "redirects", { kind })),
  })), 1);
  scoreboard(rec, t);
  table(rec, t, tiles);
  drawStory(t);
}

function ms(list = []) {
  return M.merged(list).map(([t, v]) => [t, v * 1000]);
}

function drawTiles(v) {
  const items = [
    ["tileReads", M.format(v.reads)],
    ["tileCache", M.percent(v.cacheShare)],
    ["tileDatabase", M.format(v.toDatabase)],
    ["tileShed", M.format(v.shed)],
    ["tileWrites", M.format(v.writesOk)],
    ["tileFailed", M.format(v.writesFailed)],
    ["tileP99", v.readP99Ms === null ? "–" : `${M.format(v.readP99Ms)} ms`],
    ["tileNodes", `${M.format(v.nodesUp)} / ${v.nodesTotal}`],
  ];
  const box = $("tiles");
  box.replaceChildren();
  for (const [key, value] of items) {
    const tile = htmlEl("div", { class: "tile" }, box);
    htmlEl("div", { class: "label" }, tile, tr(key));
    htmlEl("div", { class: "value" }, tile, value);
  }
}

function xTicks(svg, duration, x, y) {
  const step = [5, 10, 15, 30, 60, 120, 300, 600].find((s) => duration / s <= 6) || 600;
  for (let s = 0; s <= duration; s += step) {
    svgEl("text", { x: x(s), y, "text-anchor": "middle" }, svg, `${s} s`);
  }
}

function svgRoot(box, width, height, label) {
  const svg = svgEl("svg", { viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": label });
  box.replaceChildren(svg);
  return svg;
}

function legendRow(box, items) {
  box.replaceChildren();
  if (items.length < 2) return;
  for (const item of items) {
    const entry = htmlEl("span", {}, box);
    const swatch = htmlEl("span", { class: `swatch${item.hatch ? " hatch" : ""}` }, entry);
    if (!item.hatch) swatch.style.background = item.fill || color(item.slot);
    entry.appendChild(document.createTextNode(item.label));
  }
}

function lineChart(box, legend, t, duration, lines, digits = 0, unit = "") {
  const width = Math.max(box.clientWidth, 300), height = 200;
  const narrow = width < 520; // a phone: the labels carry the value, the legend the name
  const m = { l: 42, r: narrow ? 64 : 210, t: 10, b: 24 };
  const pw = width - m.l - m.r, ph = height - m.t - m.b;
  const top = M.niceMax(Math.max(0, ...lines.flatMap((l) => l.values.map((p) => p[1] ?? 0))));
  const x = (s) => m.l + (duration ? s / duration : 0) * pw;
  const y = (v) => m.t + ph - (v / top) * ph;
  const svg = svgRoot(box, width, height, box.parentElement.querySelector("figcaption").textContent);
  for (const v of [0, top / 2, top]) {
    svgEl("line", { class: v ? "grid" : "axis", x1: m.l, x2: m.l + pw, y1: y(v), y2: y(v) }, svg);
    svgEl("text", { x: m.l - 6, y: y(v) + 4, "text-anchor": "end" }, svg, M.format(v, v < 10 && v % 1 ? 1 : 0));
  }
  xTicks(svg, duration, x, height - 6);
  const ends = [];
  for (const line of lines) {
    const shown = line.values.filter(([s, v]) => s <= t && v !== null);
    if (!shown.length) continue;
    const d = shown.map(([s, v], i) => `${i ? "L" : "M"}${x(s).toFixed(1)},${y(v).toFixed(1)}`).join("");
    svgEl("path", { class: "line", d, stroke: color(line.slot) }, svg);
    const [ls, lv] = shown[shown.length - 1];
    if (t - ls <= 2.5) ends.push({ line, x: x(ls), y: y(lv), value: lv });
  }
  svgEl("line", { class: "cursor", x1: x(t), x2: x(t), y1: m.t, y2: m.t + ph }, svg);
  // Direct labels at the right edge for the lines above zero (the legend and the table
  // name the rest), pushed apart so they never overlap and kept inside the plot.
  const labelled = ends.filter((end) => end.value > 0).sort((a, b) => a.y - b.y);
  let floor = -Infinity;
  for (const end of labelled) {
    end.ly = Math.max(end.y, floor + 13);
    floor = end.ly;
  }
  let ceiling = m.t + ph;
  for (const end of [...labelled].reverse()) {
    end.ly = Math.min(end.ly, ceiling);
    ceiling = end.ly - 13;
  }
  for (const end of ends) {
    svgEl("circle", { cx: end.x, cy: end.y, r: 4, fill: color(end.line.slot), stroke: "var(--surface)", "stroke-width": 2 }, svg);
  }
  for (const end of labelled) {
    svgEl("text", { class: "ink", x: m.l + pw + 8, y: end.ly + 4 }, svg,
      `${narrow ? "" : `${end.line.label} `}${M.format(end.value, digits)}${unit}`);
  }
  legendRow(legend, lines.map((l) => ({ label: l.label, slot: l.slot })));
  hover(svg, { width, m, pw, ph, duration, t }, (s) => lines.map((l) => ({
    label: l.label, slot: l.slot, value: M.valueAt(l.values, s),
  })), digits, unit);
}

/** A crosshair and a tooltip with every series' value at the hovered second. */
function hover(svg, g, rowsAt, digits, unit) {
  const tip = $("tooltip");
  const guide = svgEl("line", { class: "cursor", y1: g.m.t, y2: g.m.t + g.ph, visibility: "hidden" }, svg);
  const area = svgEl("rect", { x: g.m.l, y: g.m.t, width: g.pw, height: g.ph, fill: "transparent" }, svg);
  area.addEventListener("pointermove", (event) => {
    const rect = svg.getBoundingClientRect();
    const px = ((event.clientX - rect.left) / rect.width) * g.width;
    const s = Math.max(0, Math.min(g.t, ((px - g.m.l) / g.pw) * g.duration));
    const gx = g.m.l + (s / g.duration) * g.pw;
    guide.setAttribute("x1", gx);
    guide.setAttribute("x2", gx);
    guide.setAttribute("visibility", "visible");
    tip.replaceChildren();
    htmlEl("div", {}, tip, tr("seconds", { n: Math.round(s) }));
    for (const row of rowsAt(s)) {
      const line = htmlEl("div", {}, tip);
      const swatch = htmlEl("span", { class: `swatch${row.hatch ? " hatch" : ""}` }, line);
      if (!row.hatch) swatch.style.background = row.fill || color(row.slot);
      const value = row.text ?? `${M.format(row.value, digits)}${row.value === null ? "" : unit}`;
      line.appendChild(document.createTextNode(`${row.label}: ${value}`));
    }
    tip.hidden = false;
    tip.style.left = `${Math.min(event.clientX + 14, window.innerWidth - 260)}px`;
    tip.style.top = `${event.clientY + 14}px`;
  });
  area.addEventListener("pointerleave", () => {
    tip.hidden = true;
    guide.setAttribute("visibility", "hidden");
  });
}

/** One lane per node, grouped by AZ: its role over time as colored bands. A failover is a
 * replica's band turning into a primary's while its partner's turns red. */
function nodeLanes(box, legend, rec, t) {
  const list = M.nodes(rec);
  const width = Math.max(box.clientWidth, 320);
  const narrow = width < 520;
  const m = { l: 74, r: narrow ? 86 : 200, t: 4, b: 24 }, lane = 18, gap = 6, zoneGap = 10;
  let height = m.t + m.b, previous = null;
  const rows = list.map((node) => {
    if (previous !== null && node.az !== previous) height += zoneGap;
    previous = node.az;
    const y = height - m.b;
    height += lane + gap;
    return { node, y };
  });
  const pw = width - m.l - m.r;
  const x = (s) => m.l + (rec.duration ? s / rec.duration : 0) * pw;
  const svg = svgRoot(box, width, height, tr("chartNodes"));
  const defs = svgEl("defs", {}, svg);
  const pattern = svgEl("pattern", { id: "hatch", width: 6, height: 6, patternUnits: "userSpaceOnUse",
    patternTransform: "rotate(45)" }, defs);
  svgEl("rect", { width: 6, height: 6, fill: "var(--s1)", "fill-opacity": 0.35 }, pattern);
  svgEl("line", { x1: 0, y1: 0, x2: 0, y2: 6, stroke: "var(--s1)", "stroke-width": 3 }, pattern);
  let zone = null;
  for (const { node, y } of rows) {
    if (node.az !== zone) {
      zone = node.az;
      svgEl("text", { class: "ink", x: 0, y: y + 13, "font-weight": 600 }, svg, M.zoneName(zone));
    }
    svgEl("text", { x: m.l - 8, y: y + 13, "text-anchor": "end" }, svg, node.name);
    for (const seg of M.roleSegments(rec, node.instance)) {
      if (seg.from > t) continue;
      const end = Math.min(seg.to + (rec.step || 1), t);
      const w = x(end) - x(seg.from) - 2;
      if (w <= 0) continue;
      const rect = svgEl("rect", { x: x(seg.from) + 1, y, width: w, height: lane, rx: 2,
        fill: ROLE_FILL[seg.role] }, svg);
      svgEl("title", {}, rect, `${node.name}: ${tr(`roles.${seg.role}`)}`);
    }
    const now = M.roleAt(rec, node.instance, t);
    svgEl("text", { class: "ink", x: m.l + pw + 8, y: y + 13 }, svg,
      now ? `${now === "down" ? "✕ " : ""}${tr(`roles.${now}`)}` : "–");
  }
  svgEl("line", { class: "cursor", x1: x(t), x2: x(t), y1: m.t, y2: height - m.b }, svg);
  xTicks(svg, rec.duration, x, height - 6);
  legendRow(legend, M.ROLES.map((role) => ({ label: tr(`roles.${role}`), fill: ROLE_FILL[role],
    hatch: role === "alone" })));
  hover(svg, { width, m, pw, ph: height - m.t - m.b, duration: rec.duration, t }, (s) =>
    list.map((node) => {
      const role = M.roleAt(rec, node.instance, s);
      return { label: node.name, fill: role ? ROLE_FILL[role] : "var(--s0)", hatch: role === "alone",
        text: role ? tr(`roles.${role}`) : "–" };
    }), 0, "");
}

function scoreboard(rec, t) {
  const box = $("score");
  box.replaceChildren();
  const board = rec.run && rec.run.scoreboard;
  const ended = M.timeline(rec).find((e) => e.kind === "run_ended");
  const atEnd = state.mode === "live" || t >= (ended ? ended.t : rec.duration - 2) - 0.01;
  if (!board || !atEnd) {
    htmlEl("p", { class: "muted" }, box, tr("scorePending"));
    return;
  }
  const list = htmlEl("ul", {}, box);
  for (const [check, ok] of Object.entries(board.checks)) {
    htmlEl("li", { class: ok ? "status-good" : "status-critical" }, list,
      `${ok ? "✓" : "✕"} ${M.checkText(state.lang, check)} (${tr(ok ? "passed" : "failed")})`);
  }
  const lost = Object.values(board.writes.lost || {}).reduce((a, b) => a + b, 0);
  const rows = [
    ["countAcked", M.format(board.writes.acknowledged)],
    ["countConfirmed", M.format(board.writes.confirmed)],
    ["countLost", M.format(lost)],
    ["countLostConfirmed", M.format(board.writes.lost_confirmed)],
    ["countOutage", M.outages(board, (n) => tr("seconds", { n }))],
    ["countHit", M.percent(board.hit_ratio)],
    ["countDb", M.format(board.database.reads)],
    ["countPeak", `${M.format(board.database.peak_in_flight)} / ${M.format(board.database.cap)}`],
    ["countShed", M.format(board.reads?.shed ?? 0)],
    ["countFailOpen", M.format(board.limiter?.fail_open ?? 0)],
  ];
  for (const move of board.reshards || []) {
    rows.push([tr("countReshard", { method: tr(`methods.${move.method}`) }),
      tr("countReshardValue", { keys: move.keys, s: M.format(move.seconds, 1) })]);
  }
  const followed = (kind) => Object.values(board.redirects || {}).reduce((a, r) => a + (r[kind] || 0), 0);
  if ((board.reshards || []).length) {
    rows.push(["countAsk", M.format(followed("ask"))], ["countMoved", M.format(followed("moved"))]);
  }
  const counts = htmlEl("table", {}, box);
  for (const [key, value] of rows) {
    const row = htmlEl("tr", {}, counts);
    htmlEl("td", {}, row, key.startsWith("count") ? tr(key) : key);
    htmlEl("td", {}, row, value);
  }
}

function table(rec, t, tiles) {
  const body = $("table").querySelector("tbody");
  body.replaceChildren();
  const add = (label, value) => {
    const row = htmlEl("tr", {}, body);
    htmlEl("td", {}, row, label);
    htmlEl("td", {}, row, value);
  };
  add(tr("time"), tr("seconds", { n: Math.round(t) }));
  add(tr("tileReads"), M.format(tiles.reads));
  add(tr("tileCache"), M.percent(tiles.cacheShare));
  add(tr("tileDatabase"), M.format(tiles.toDatabase));
  add(tr("tileShed"), M.format(tiles.shed));
  add(tr("tileDb"), `${M.format(tiles.dbPeak)} / ${M.format(tiles.dbCap)}`);
  add(tr("tileWrites"), M.format(tiles.writesOk));
  add(tr("tileFailed"), M.format(tiles.writesFailed));
  add(tr("tileP99"), `${M.format(tiles.readP99Ms)} ms`);
  for (const node of M.nodes(rec)) {
    const role = M.roleAt(rec, node.instance, t);
    add(`${M.zoneName(node.az)} ${node.name}`, role ? tr(`roles.${role}`) : "–");
  }
  for (const line of M.slotLines(rec)) add(`${tr("chartSlots")}: ${line.name}`, M.format(M.valueAt(line.values, t)));
  for (const kind of M.REDIRECTS) {
    add(tr(`redirects.${kind}`), M.format(M.sumAt(M.series(rec, "redirects", { kind }), t), 1));
  }
}

// The story: the chapter at the playhead, told as problem, cause and solution, with the
// cards it talks about outlined. Glossary terms are buttons that show their definition.

function drawChapterList() {
  const list = $("chapters");
  list.replaceChildren();
  $("story").hidden = !state.chapters.length;
  state.chapters.forEach((chapter, i) => {
    const item = htmlEl("li", {}, list);
    const title = tr(`story.${chapter.id}.title`, chapter.vars);
    const button = htmlEl("button", { type: "button", "data-index": String(i), title, "aria-label": title }, item);
    htmlEl("span", { class: "num" }, button, `${i + 1}`);
    htmlEl("span", { class: "name" }, button, `. ${title}`);
    button.addEventListener("click", () => goToChapter(i));
  });
}

function goToChapter(i) {
  const chapter = state.chapters[Math.max(0, Math.min(i, state.chapters.length - 1))];
  if (!chapter) return;
  stopPlaying();
  seek(chapter.t);
}

/** Text with [[term]] marks, as text nodes and term buttons. A term and the punctuation
 * touching it ("(outbox)," for example) stay on one line. */
function richText(node, text) {
  node.replaceChildren();
  const parts = M.terms(text, state.lang).map((part) => ({ ...part }));
  parts.forEach((part, i) => {
    if (!part.term) return;
    const before = parts[i - 1], after = parts[i + 1];
    part.lead = before && !before.term ? before.text.match(/\S*$/)[0] : "";
    part.tail = after && !after.term ? after.text.match(/^\S*/)[0] : "";
    if (part.lead) before.text = before.text.slice(0, -part.lead.length);
    if (part.tail) after.text = after.text.slice(part.tail.length);
  });
  for (const part of parts) {
    if (!part.term) { node.appendChild(document.createTextNode(part.text)); continue; }
    const group = htmlEl("span", { class: "nowrap" }, node, part.lead || null);
    const button = htmlEl("button", { type: "button", class: "term", "data-term": part.term }, group, part.text);
    if (part.tail) group.appendChild(document.createTextNode(part.tail));
    tipOn(button, () => tr(`glossary.${part.term}.text`), () => tr(`glossary.${part.term}.name`));
  }
}

function drawStory(t) {
  if (!state.chapters.length) return;
  const index = M.chapterAt(state.chapters, t);
  const key = `${index}:${state.lang}`;
  for (const button of $("chapters").querySelectorAll("button")) {
    const i = Number(button.dataset.index);
    button.classList.toggle("current", i === index);
    button.classList.toggle("past", i < index);
    if (i === index) button.setAttribute("aria-current", "step"); else button.removeAttribute("aria-current");
  }
  if (state.shown === key) return;
  state.shown = key;
  const chapter = state.chapters[index];
  const text = (field) => tr(`story.${chapter.id}.${field}`, chapter.vars);
  $("ch-count").textContent = tr("chapter", { n: index + 1, total: state.chapters.length });
  $("ch-title").textContent = text("title");
  richText($("ch-problem"), text("problem"));
  richText($("ch-cause"), text("cause"));
  const more = M.tr(state.lang, `story.${chapter.id}.solution2`) !== `story.${chapter.id}.solution2`
    && !(chapter.skip || []).includes("solution2");
  richText($("ch-solution"), more ? `${text("solution")} ${text("solution2")}` : text("solution"));
  const watch = $("ch-watch");
  watch.replaceChildren();
  chapter.watch.forEach((id, i) => {
    if (i) watch.appendChild(document.createTextNode(" · "));
    const link = htmlEl("button", { type: "button", class: "term" }, watch, tr(CARD[id]));
    link.addEventListener("click", () => cardOf(id)?.scrollIntoView({ behavior: "smooth", block: "center" }));
  });
  for (const node of document.querySelectorAll(".spot")) node.classList.remove("spot");
  for (const id of chapter.watch) cardOf(id)?.classList.add("spot");
  $("ch-prev").disabled = index === 0;
  $("ch-next").disabled = index === state.chapters.length - 1;
}

const cardOf = (id) => (id === "tiles" ? $("tiles") : $(`card-${id}`));

/** Where the recording comes from, and where to check it. */
function drawSource() {
  const box = $("source");
  box.replaceChildren();
  const rec = state.rec;
  if (!rec || state.mode === "live") return;
  const date = new Date(rec.started_at * 1000).toLocaleDateString(state.lang === "pt" ? "pt-BR" : "en",
    { day: "numeric", month: "long", year: "numeric" });
  const parts = [tr("recorded", { date, run: rec.run?.run_id || "?" })];
  if (rec.source?.commit) parts.push(tr("recordedAt", { commit: String(rec.source.commit).slice(0, 7),
    machine: rec.source.machine || "?" }));
  box.appendChild(document.createTextNode(`${parts.join(" ")} `));
  for (const [key, url] of [["linkCode", M.LINKS.code], ["linkRun", M.LINKS.run], ["linkTests", M.LINKS.tests]]) {
    htmlEl("a", { href: url, target: "_blank", rel: "noopener" }, box, tr(key));
    box.appendChild(document.createTextNode(" "));
  }
}

/** A definition shown on hover, keyboard focus or tap, in the shared tooltip box. */
function tipOn(node, body, title = null) {
  const tip = $("tooltip");
  const show = () => {
    tip.replaceChildren();
    if (title) htmlEl("strong", {}, tip, title());
    htmlEl("p", { class: "def" }, tip, body());
    tip.hidden = false;
    const box = node.getBoundingClientRect();
    const left = Math.min(Math.max(box.left, 8), window.innerWidth - tip.offsetWidth - 8);
    const below = box.bottom + 8 + tip.offsetHeight < window.innerHeight;
    tip.style.left = `${left}px`;
    tip.style.top = `${below ? box.bottom + 8 : box.top - tip.offsetHeight - 8}px`;
  };
  const hide = () => { tip.hidden = true; };
  node.addEventListener("pointerenter", show);
  node.addEventListener("pointerleave", hide);
  node.addEventListener("focus", show);
  node.addEventListener("blur", hide);
  node.addEventListener("click", () => (tip.hidden ? show() : hide()));
}

function drawHelp() {
  for (const card of document.querySelectorAll("[data-help]")) {
    const caption = card.querySelector("figcaption");
    let button = caption.querySelector(".help");
    if (!button) {
      button = htmlEl("button", { type: "button", class: "help" }, caption, "?");
      tipOn(button, () => tr(`help.${card.dataset.help}`), () => tr(CARD[card.dataset.help]));
    }
    button.setAttribute("aria-label", tr("helpLabel"));
  }
}

function drawGlossary() {
  const list = $("glossary");
  list.replaceChildren();
  const entries = Object.keys(M.TEXT[state.lang].glossary)
    .map((key) => [tr(`glossary.${key}.name`), tr(`glossary.${key}.text`)])
    .sort((a, b) => a[0].localeCompare(b[0], state.lang));
  for (const [name, text] of entries) {
    htmlEl("dt", {}, list, name);
    htmlEl("dd", {}, list, text);
  }
}

function drawLivePanel() {
  if (!state.api) return;
  const status = state.status;
  const running = status && status.state !== "done";
  const mine = running && myToken(status);
  $("live-start").hidden = Boolean(running);
  $("live-controls").hidden = !(mine && status.state === "running");
  $("live-text").textContent = !running ? tr("liveIntro")
    : status.state === "preparing" ? tr("preparing")
      : status.state === "restoring" ? tr("restoring")
        : mine ? tr("yourRun") : tr("watching");
  if (mine && status.state === "running") {
    const nodes = Object.values(status.nodes || {});
    const allUp = nodes.length > 0 && nodes.every((n) => n.state === "up");
    const run = { run: status };
    const moving = M.resharding(run), moved = M.timeline(run).some((e) => e.kind === "reshard");
    for (const id of ["kill", "partition", "zone"]) $(id).disabled = !allUp || moving;
    $("heal").disabled = allUp;
    for (const id of ["reshard-legacy", "reshard-atomic"]) $(id).disabled = !allUp || moved;
  }
}

function applyLanguage() {
  M.useLanguage(state.lang);
  document.documentElement.lang = state.lang === "pt" ? "pt-BR" : "en";
  document.title = tr("title");
  for (const node of document.querySelectorAll("[data-i18n]")) node.textContent = tr(node.dataset.i18n);
  $("lang").textContent = tr("lang");
  $("play").textContent = tr(playLabel());
  $("kill").textContent = tr("killPrimary");
  $("partition").textContent = tr("partitionPrimary");
  $("zone").textContent = tr("zoneDown");
  drawHelp();
  drawGlossary();
  if (state.rec) {
    drawMarks();
    drawChapterList();
    drawSource();
  }
  render();
}

$("lang").addEventListener("click", () => {
  state.lang = state.lang === "pt" ? "en" : "pt";
  localStorage.setItem("lang", state.lang);
  applyLanguage();
});
$("play").addEventListener("click", togglePlay);
$("ch-prev").addEventListener("click", () => goToChapter(M.chapterAt(state.chapters, state.t) - 1));
$("ch-next").addEventListener("click", () => goToChapter(M.chapterAt(state.chapters, state.t) + 1));
$("time").addEventListener("input", (event) => { stopPlaying(); seek(Number(event.target.value)); });
$("start").addEventListener("click", startRun);
$("kill").addEventListener("click", () => control("kill-primary", { shard: SHARD }));
$("partition").addEventListener("click", () => control("partition-primary", { shard: SHARD }));
$("zone").addEventListener("click", () => control("zone-down", { az: ZONE }));
$("heal").addEventListener("click", () => control("heal"));
$("reshard-legacy").addEventListener("click", () => control("reshard", { method: "legacy" }));
$("reshard-atomic").addEventListener("click", () => control("reshard", { method: "atomic" }));
$("stop").addEventListener("click", () => control("stop"));
window.addEventListener("resize", () => { if (state.rec) drawMarks(); render(); });
boot();
