// The "Black Friday" page: plays a recorded run (no server needed) or follows a live one.
// Both arrive in recording.py's format, so one renderer draws them. Every value written
// to the page goes through textContent or an SVG attribute, never through innerHTML.
import * as M from "./model.js";

const $ = (id) => document.getElementById(id);
const SVG = "http://www.w3.org/2000/svg";
const START = { orders: 600, seconds: 60 };
const POLL_MS = 2000;
const ZONE = "az-b"; // the zone the button takes down: any one of the three would do

const state = {
  // ?lang=en or ?lang=pt (a link from the landing page) wins over the saved choice.
  lang: (new URLSearchParams(location.search).get("lang") || localStorage.getItem("lang")
    || navigator.language || "pt").startsWith("pt") ? "pt" : "en",
  rec: null, names: new Map(), t: 0, playing: false, mode: "loading",
  api: false, status: null, follow: true, timer: null, frame: 0,
  chapters: [], shown: null, // the chapter on screen, and its language: redrawn when either changes
};
const CARD = { flow: "chartFlow", charge: "chartCharge", lanes: "chartLanes", groups: "chartGroups",
  steps: "chartSteps", azs: "azTitle", score: "scoreTitle", tiles: "tilesName" };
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
  // ?chapter=3 opens the replay at that chapter: a link can point at one moment of the story.
  const wanted = Number(new URLSearchParams(location.search).get("chapter"));
  const chapter = Number.isInteger(wanted) ? state.chapters[wanted - 1] : null;
  state.t = chapter ? chapter.t : 0;
  render();
}

function useRecording(rec, mode) {
  state.rec = rec;
  state.mode = mode;
  state.names = M.consumerNames(rec);
  state.chapters = M.chapters(rec);
  state.shown = null;
  drawChapterList();
  drawSource();
  const slider = $("time");
  slider.max = String(Math.max(rec.duration, 1));
  drawMarks();
}

// Live mode: poll the run's status and its series; the slider follows the live edge.

function myToken(status) {
  const saved = JSON.parse(sessionStorage.getItem("bf-run") || "null");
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
    const rec = await getJSON("/demo/runs/current/series");
    useRecording(rec, "live");
    if (state.follow) state.t = rec.duration;
  } catch (error) {
    $("live-error").textContent = String(error.message);
  }
  if (state.status && state.status.state === "done" && state.rec && M.isFinished(state.rec)) {
    clearInterval(state.timer);
  }
  render();
}

async function control(path, body = {}) {
  const token = myToken(state.status);
  $("live-error").textContent = "";
  try {
    await getJSON(`/demo/runs/current/${path}`, { method: "POST", body: JSON.stringify(body),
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
    const run = await getJSON("/demo/runs", { method: "POST", body: JSON.stringify(START),
      headers: { "Content-Type": "application/json" } });
    sessionStorage.setItem("bf-run", JSON.stringify({ run_id: run.run_id, token: run.control_token }));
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

function drawMarks() {
  const box = $("marks");
  box.replaceChildren();
  const rec = state.rec;
  if (!rec || !rec.duration) return;
  const at = (t) => `${(t / rec.duration) * 100}%`;
  const seen = new Set();
  for (const event of M.timeline(rec)) {
    if (event.kind === "assigned" || event.kind === "revoked") {
      const second = Math.round(event.t);
      if (seen.has(second)) continue;
      seen.add(second);
      const tick = htmlEl("span", { class: "tick" }, box);
      tick.style.left = at(event.t);
    }
  }
  // Labels go on the first of three rows where they fit, measured in pixels, so they never
  // overlap at any width; one that fits nowhere becomes a dot, its text in the tooltip.
  // A run starts by setting the pool back to one consumer: not a mark of its own.
  const marks = M.timeline(rec).filter((e) => M.MILESTONES.includes(e.kind)
    && !(e.kind === "scaled" && e.t < 1));
  const width = box.clientWidth, rows = [], gap = 6, ROWS = 3;
  for (const event of marks) {
    const label = tr(`events.${event.kind}`, { n: event.consumers, zone: M.zoneName(event.zone) });
    const mark = htmlEl("button", { type: "button", class: "mark", title: label, "aria-label": label },
      box, label);
    const x = (event.t / rec.duration) * width;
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
  lineChart($("flow"), $("flow-legend"), t, rec.duration, [
    { label: tr("seriesIn"), slot: 1, values: merged(rec.series.orders_in) },
    { label: tr("seriesSettled"), slot: 2, values: merged(rec.series.settled) },
  ], 1);
  lineChart($("charge"), $("charge-legend"), t, rec.duration, [
    { label: "p50", slot: 1, values: merged(rec.series.time_to_charge_p50) },
    { label: "p99", slot: 2, values: merged(rec.series.time_to_charge_p99) },
  ], 1, " s");
  lineChart($("groups"), $("groups-legend"), t, rec.duration, M.GROUPS.map((group, i) => ({
    label: tr(`groups.${group}`), slot: i + 1,
    values: merged(M.series(rec, "lag_by_group", { group })),
  })));
  lanes($("lanes"), $("lanes-legend"), rec, t);
  stepBars($("steps"), rec, t);
  zones(rec, t, tiles);
  scoreboard(rec, t);
  table(rec, t, tiles);
  drawStory(t);
}

const merged = M.merged;

function drawTiles(v) {
  const items = [
    ["tileOrders", M.format(v.ordersIn, 1)],
    ["tileLag", M.format(v.paymentLag)],
    ["tileConsumers", M.format(v.consumers)],
    ["tileCharge", v.chargeP99 === null ? "–" : `${M.format(v.chargeP99, 1)} s`],
    ["tileDead", M.format(v.deadLetters)],
    ["tileBrokers", `${M.format(v.brokersUp)} / ${v.brokersTotal}`],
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
    const entry = htmlEl("span", { title: item.title || "" }, box);
    const swatch = htmlEl("span", { class: "swatch" }, entry);
    swatch.style.background = color(item.slot);
    entry.appendChild(document.createTextNode(item.label));
  }
}

function lineChart(box, legend, t, duration, lines, digits = 0, unit = "") {
  const width = Math.max(box.clientWidth, 300), height = 200;
  const narrow = width < 520; // a phone: the labels carry the value, the legend the name
  const m = { l: 42, r: narrow ? 64 : 104, t: 10, b: 24 };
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
    ends.push({ line, x: x(ls), y: y(lv), value: lv });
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
  hover(svg, box, { width, m, pw, ph, duration, t }, (s) => lines.map((l) => ({
    label: l.label, slot: l.slot, value: M.valueAt(l.values, s),
  })), digits, unit);
}

/** A crosshair and a tooltip with every series' value at the hovered second. */
function hover(svg, box, g, valuesAt, digits, unit) {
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
    for (const row of valuesAt(s)) {
      const line = htmlEl("div", {}, tip);
      const swatch = htmlEl("span", { class: "swatch" }, line);
      swatch.style.background = color(row.slot);
      line.appendChild(document.createTextNode(`${row.label}: ${M.format(row.value, digits)}${row.value === null ? "" : unit}`));
    }
    tip.hidden = false;
    tip.style.left = `${Math.min(event.clientX + 14, window.innerWidth - 230)}px`;
    tip.style.top = `${event.clientY + 14}px`;
  });
  area.addEventListener("pointerleave", () => {
    tip.hidden = true;
    guide.setAttribute("visibility", "hidden");
  });
}

/** One lane per partition: its queue over time, with a strip in the owner's color. */
function lanes(box, legend, rec, t) {
  const parts = M.partitions(rec);
  const width = Math.max(box.clientWidth, 320);
  const m = { l: 34, r: 128, t: 6, b: 24 }, lane = 30, strip = 6, gap = 12;
  const height = m.t + parts.length * (lane + strip + gap) + m.b;
  const pw = width - m.l - m.r;
  const lagSeries = rec.series.lag_by_partition || [];
  const top = M.niceMax(M.maxValue(lagSeries));
  const x = (s) => m.l + (rec.duration ? s / rec.duration : 0) * pw;
  const svg = svgRoot(box, width, height, tr("chartLanes"));
  const seen = new Set();
  parts.forEach((p, i) => {
    const y0 = m.t + i * (lane + strip + gap);
    const base = y0 + lane;
    const values = (lagSeries.find((s) => s.labels.partition === p)?.values || [])
      .filter(([s, v]) => s <= t && v !== null);
    if (values.length) {
      const y = (v) => base - (v / top) * (lane - 2);
      const line = values.map(([s, v], k) => `${k ? "L" : "M"}${x(s).toFixed(1)},${y(v).toFixed(1)}`).join("");
      const last = values[values.length - 1][0];
      svgEl("path", { d: `${line}L${x(last).toFixed(1)},${base}L${x(values[0][0]).toFixed(1)},${base}Z`,
        fill: color(1), "fill-opacity": 0.2 }, svg);
      svgEl("path", { class: "line", d: line, stroke: color(1), "stroke-width": 1.5 }, svg);
    }
    svgEl("line", { class: "axis", x1: m.l, x2: m.l + pw, y1: base, y2: base }, svg);
    svgEl("text", { x: m.l - 8, y: base - 8, "text-anchor": "end" }, svg, tr("partition", { n: Number(p) }));
    for (const seg of M.ownerSegments(rec, p)) {
      if (seg.from > t) continue;
      const end = Math.min(seg.to + (rec.step || 1), t);
      const w = x(end) - x(seg.from) - 2;
      if (w <= 0) continue;
      seen.add(seg.owner);
      const name = state.names.get(seg.owner);
      const rect = svgEl("rect", { x: x(seg.from) + 1, y: base + 2, width: w, height: strip, rx: 1.5,
        fill: color(name?.slot) }, svg);
      svgEl("title", {}, rect, `${name?.name || ""} (${seg.owner})`);
    }
    const owner = M.ownerAt(rec, p, t);
    const lag = M.valueAt(lagSeries.find((s) => s.labels.partition === p)?.values || [], t);
    svgEl("text", { class: "ink", x: m.l + pw + 8, y: base - 8 }, svg,
      `${owner ? state.names.get(owner)?.name : tr("nobody")} · ${M.format(lag)}`);
  });
  svgEl("line", { class: "cursor", x1: x(t), x2: x(t), y1: m.t, y2: height - m.b }, svg);
  xTicks(svg, rec.duration, x, height - 6);
  legendRow(legend, [...state.names.entries()].filter(([owner]) => seen.has(owner))
    .map(([owner, n]) => ({ label: n.name, slot: n.slot, title: owner })));
  htmlEl("span", {}, legend, tr("laneScale", { n: top }));
}

function stepBars(box, rec, t) {
  const used = M.STEPS.filter((step) => !step.startsWith("release") && !step.startsWith("cancel")
    || M.maxValue(M.series(rec, "in_flight", { step })) > 0);
  const rows = M.stepsAt(rec, t).filter((row) => used.includes(row.step));
  const top = M.niceMax(Math.max(1, ...used.map((step) => M.maxValue(M.series(rec, "in_flight", { step })))));
  const width = Math.max(box.clientWidth, 300), label = 150, row = 24;
  const height = rows.length * row + 6;
  const pw = width - label - 50;
  const svg = svgRoot(box, width, height, tr("chartSteps"));
  rows.forEach((r, i) => {
    const y = i * row + 4;
    const pivot = r.step === M.PIVOT;
    svgEl("text", { class: pivot ? "ink" : "", x: label - 8, y: y + 12, "text-anchor": "end",
      "font-weight": pivot ? 600 : 400 }, svg, `${pivot ? "◆ " : ""}${tr(`steps.${r.step}`)}`);
    const w = (r.value / top) * pw;
    if (w > 0) svgEl("rect", { x: label, y: y + 2, width: Math.max(w, 2), height: 14, rx: 2, fill: color(1) }, svg);
    svgEl("text", { class: "ink", x: label + Math.max(w, 0) + 6, y: y + 13 }, svg, M.format(r.value));
  });
  svgEl("line", { class: "axis", x1: label, x2: label, y1: 0, y2: rows.length * row + 4 }, svg);
  htmlEl("p", { class: "note" }, box, `◆ ${tr("pivotNote")}`);
}

function zones(rec, t, tiles) {
  const box = $("azs");
  box.replaceChildren();
  for (const s of [...(rec.series.brokers_up || [])].sort((a, b) => (a.labels.rack < b.labels.rack ? -1 : 1))) {
    const up = M.valueAt(s.values, t) === 1;
    const zone = htmlEl("div", { class: "az" }, box);
    htmlEl("strong", {}, zone, s.labels.rack || "?");
    htmlEl("span", { class: up ? "status-good" : "status-critical" }, zone, `${up ? "●" : "✕"} ${tr(up ? "up" : "down")}`);
  }
  $("isr").textContent = tiles.minIsr === null ? "" : tr("minIsr", { n: tiles.minIsr });
}

function scoreboard(rec, t) {
  const box = $("score");
  box.replaceChildren();
  const board = rec.run && rec.run.scoreboard;
  const ended = M.timeline(rec).find((e) => e.kind === "run_ended");
  const atEnd = state.mode === "live" || t >= (ended ? ended.t : rec.duration - 2) - 0.01;
  if (!board || !M.isFinished(rec) || !atEnd) {
    htmlEl("p", { class: "muted" }, box, tr("scorePending"));
    return;
  }
  const list = htmlEl("ul", {}, box);
  for (const [check, ok] of Object.entries(board.checks)) {
    htmlEl("li", { class: ok ? "status-good" : "status-critical" }, list,
      `${ok ? "✓" : "✕"} ${tr(`checks.${check}`)} (${tr(ok ? "passed" : "failed")})`);
  }
  const counts = htmlEl("table", {}, box);
  const rows = [
    ["countSent", board.orders.sent], ["countCompleted", board.orders.completed],
    ["countCancelled", board.orders.cancelled], ["countCharged", board.charged],
  ];
  if (board.stripe) rows.push(["countTwice", board.stripe.orders_charged_twice], ["countRefunds", board.stripe.refunds]);
  for (const [key, value] of rows) {
    const tr_ = htmlEl("tr", {}, counts);
    htmlEl("td", {}, tr_, tr(key));
    htmlEl("td", {}, tr_, M.format(value));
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
  add(tr("tileOrders"), M.format(tiles.ordersIn, 1));
  add(tr("tileConsumers"), M.format(tiles.consumers));
  add(tr("tileCharge"), M.format(tiles.chargeP99, 1));
  add(tr("tileDead"), M.format(tiles.deadLetters));
  add(tr("tileBrokers"), `${M.format(tiles.brokersUp)} / ${tiles.brokersTotal}`);
  for (const group of M.GROUPS) {
    add(`${tr("chartGroups")}: ${tr(`groups.${group}`)}`,
      M.format(M.sumAt(M.series(rec, "lag_by_group", { group }), t)));
  }
  for (const p of M.partitions(rec)) {
    const owner = M.ownerAt(rec, p, t);
    add(`${tr("partition", { n: Number(p) })}`, `${M.format(M.valueAt(
      (rec.series.lag_by_partition || []).find((s) => s.labels.partition === p)?.values || [], t))} · ${owner ? `${state.names.get(owner)?.name} (${owner})` : tr("nobody")}`);
  }
  for (const row of M.stepsAt(rec, t)) add(`${tr("chartSteps")}: ${tr(`steps.${row.step}`)}`, M.format(row.value));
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
  $("live-controls").hidden = !mine;
  $("live-text").textContent = !running ? tr("liveIntro") : mine ? tr("yourRun") : tr("watching");
  if (mine) {
    const count = (status.consumers.payment || []).length;
    $("consumer-count").textContent = tr("consumersLabel", { n: count });
    $("fewer").disabled = count <= 1;
    $("more").disabled = count >= 8;
    $("stop").disabled = status.state !== "generating";
    drawZoneButton(status.zones);
  }
}

/** The "take down an AZ" button: only with the zones service, and one zone at a time. */
function drawZoneButton(zones) {
  const button = $("zone");
  const now = zones ? zones[ZONE] : undefined;
  button.hidden = !now;
  if (!now) return;
  const zone = M.zoneName(ZONE);
  const others = Object.entries(zones).filter(([az]) => az !== ZONE).every(([, s]) => s === "up");
  button.textContent = tr(now === "up" ? "zoneDown" : now === "down" ? "zoneUp" : "zoneStarting", { zone });
  button.title = tr("zoneNote", { zone });
  button.disabled = now === "starting" || (now === "up" && !others);
  button.dataset.action = now === "up" ? "down" : "up";
}

function applyLanguage() {
  document.documentElement.lang = state.lang === "pt" ? "pt-BR" : "en";
  document.title = tr("title");
  for (const node of document.querySelectorAll("[data-i18n]")) node.textContent = tr(node.dataset.i18n);
  $("lang").textContent = tr("lang");
  $("play").textContent = tr(playLabel());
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
$("more").addEventListener("click", () => control("consumers", { count: (state.status.consumers.payment || []).length + 1 }));
$("fewer").addEventListener("click", () => control("consumers", { count: (state.status.consumers.payment || []).length - 1 }));
$("kill").addEventListener("click", () => control("kill"));
$("zone").addEventListener("click", (event) =>
  control("zone", { zone: ZONE, action: event.currentTarget.dataset.action }));
$("stop").addEventListener("click", () => control("stop"));
window.addEventListener("resize", () => { if (state.rec) drawMarks(); render(); });
boot();
