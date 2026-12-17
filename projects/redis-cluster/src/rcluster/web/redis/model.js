// What the page shows at second t of a storm, from a recording (recording.py's format):
// pure functions, no DOM, so `node --test` checks them. A live run arrives in the same
// format, growing.

export const OUTCOMES = ["cache", "database", "fallback", "shed", "limited"];
export const SHARDS = ["A", "B", "C"];
export const ROLES = ["primary", "replica", "alone", "down"];
export const MILESTONES = ["formed", "run_started", "kill-primary", "partition-primary",
  "zone-down", "heal", "reshard", "reshard_done", "reshard_failed", "load_ended", "restored",
  "run_ended"];
export const REDIRECTS = ["ask", "moved", "tryagain"];

/** The value at time t: the last point at or before t, if it is recent (a series that
 * stopped, like a dead node's role, has no value). */
export function valueAt(values, t, stale = 2.5) {
  let lo = 0, hi = values.length - 1, found = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (values[mid][0] <= t) { found = mid; lo = mid + 1; } else { hi = mid - 1; }
  }
  if (found < 0 || t - values[found][0] > stale) return null;
  return values[found][1];
}

export function series(rec, name, labels = {}) {
  return (rec.series[name] || []).filter((s) =>
    Object.entries(labels).every(([k, v]) => s.labels[k] === v));
}

export function sumAt(list, t) {
  let total = null;
  for (const s of list) {
    const v = valueAt(s.values, t);
    if (v !== null) total = (total ?? 0) + v;
  }
  return total;
}

/** One list of points from several series, summed per timestamp. */
export function merged(list = []) {
  const sums = new Map();
  for (const s of list) for (const [t, v] of s.values) {
    if (v === null) continue;
    sums.set(t, (sums.get(t) ?? 0) + v);
  }
  return [...sums.entries()].sort((a, b) => a[0] - b[0]);
}

/** The six nodes, by AZ then name: [{instance, name, az}]. Names come with the recording
 * (the fault service's labels); without them, the address stands in. */
export function nodes(rec) {
  const known = rec.nodes || {};
  return (rec.series.node_up || []).map((s) => ({
    instance: s.labels.instance,
    name: known[s.labels.instance]?.name || s.labels.instance,
    az: known[s.labels.instance]?.az || s.labels.az || "",
  })).sort((a, b) => (a.az + a.name < b.az + b.name ? -1 : 1));
}

/** Slots served over time, one line per node that served any: [{instance, name, values}],
 * in the nodes' order (so a node keeps its color from run to run). */
export function slotLines(rec) {
  return nodes(rec).map((node) => ({ ...node, values: merged(series(rec, "slots", { node: node.instance })) }))
    .filter((line) => line.values.some(([, v]) => v > 0));
}

/** Whether slots are moving at t: a "reshard" event with no end yet. */
export function resharding(rec, t = Infinity) {
  let open = false;
  for (const e of timeline(rec)) {
    if (e.t > t) break;
    if (e.kind === "reshard") open = true;
    if (e.kind === "reshard_done" || e.kind === "reshard_failed") open = false;
  }
  return open;
}

/** What a node is at t: "down" (does not answer), "alone" (answers, but sees the cluster
 * as down: cut off from the others, or for the moment of a failover), "primary",
 * "replica", or null (no data). */
export function roleAt(rec, instance, t) {
  const up = sumAt(series(rec, "node_up", { instance }), t);
  if (up === 0) return "down";
  if (sumAt(series(rec, "cluster_ok", { instance }), t) === 0) return "alone";
  for (const s of series(rec, "role", { instance })) {
    if (valueAt(s.values, t, 1.5) !== null) return s.labels.role === "master" ? "primary" : "replica";
  }
  return up === null ? null : "down";
}

/** A node's roles over the run, as [{from, to, role}], one point per step. */
export function roleSegments(rec, instance, step = rec.step || 1) {
  const segments = [];
  for (let t = 0; t <= rec.duration + 1e-9; t += step) {
    const role = roleAt(rec, instance, t);
    const last = segments[segments.length - 1];
    if (last && last.role === role) last.to = t;
    else segments.push({ from: t, to: t, role });
  }
  return segments.filter((s) => s.role !== null);
}

/** The run's events (seconds from its start), oldest first. */
export function timeline(rec) {
  return [...((rec.run && rec.run.events) || [])].sort((a, b) => a.t - b.t);
}

/** The headline numbers at time t. */
export function tiles(rec, t) {
  const reads = Object.fromEntries(OUTCOMES.map((o) => [o, sumAt(series(rec, "reads", { outcome: o }), t)]));
  const answered = ["cache", "database", "fallback", "shed"].reduce((a, o) => a + (reads[o] ?? 0), 0);
  const writes = (outcomes) => sumAt((rec.series.writes || []).filter((s) => outcomes.includes(s.labels.outcome)), t);
  const up = rec.series.node_up || [];
  const p99 = sumAt(rec.series.read_p99 || [], t);
  return {
    reads: answered + (reads.limited ?? 0),
    cacheShare: answered ? (reads.cache ?? 0) / answered : null,
    toDatabase: (reads.database ?? 0) + (reads.fallback ?? 0),
    shed: reads.shed,
    writesOk: writes(["confirmed", "acknowledged"]),
    writesFailed: writes(["failed"]),
    readP99Ms: p99 === null ? null : p99 * 1000,
    dbPeak: sumAt(rec.series.db_in_flight_peak || [], t),
    dbCap: sumAt(rec.series.db_cap || [], t),
    nodesUp: up.filter((s) => valueAt(s.values, t) === 1).length,
    nodesTotal: up.length,
  };
}

/** Accepted writes per second of one shard (confirmed or not). */
export function shardWrites(rec, shard) {
  return merged((rec.series.writes || []).filter((s) => s.labels.shard === shard
    && s.labels.outcome !== "failed"));
}

export function isFinished(rec) {
  return Boolean(rec.run && rec.run.scoreboard);
}

let locale = "pt-BR";

/** Numbers in the page's language (14.335 in Portuguese, 14,335 in English). */
export function useLanguage(lang) {
  locale = lang === "pt" ? "pt-BR" : "en-US";
}

export function format(value, digits = 0) {
  if (value === null || value === undefined || Number.isNaN(value)) return "–";
  return Number(value).toLocaleString(locale, { maximumFractionDigits: digits,
    minimumFractionDigits: digits });
}

export function percent(share) {
  return share === null || share === undefined ? "–" : `${format(share * 100, 0)}%`;
}

/** A round upper bound for an axis: 1, 2 or 5 times a power of ten. */
export function niceMax(value) {
  if (!(value > 0)) return 1;
  const power = 10 ** Math.floor(Math.log10(value));
  for (const m of [1, 2, 5, 10]) if (value <= m * power) return m * power;
  return 10 * power;
}

/** "B: 8 s, C: 1 s": the shards that refused writes for half a second or more. */
export function outages(board, seconds) {
  const long = Object.entries(board.outage_seconds || {}).filter(([, s]) => s >= 0.5);
  return long.length ? long.map(([shard, s]) => `${shard}: ${seconds(s)}`).join(", ") : "–";
}

/** "az-b" -> "AZ-b". */
export function zoneName(az) {
  return az ? `AZ-${String(az).replace(/^az-/, "")}` : "";
}

// The story: chapters tied to the run's events, each told as problem, cause and solution.
// The numbers in the text come from the recording, so a new recording tells its own story.

export const REPO = "https://github.com/UilSiqueira/portfolio";
export const LINKS = {
  code: `${REPO}/tree/main/projects/redis-cluster`,
  run: `${REPO}/tree/main/projects/redis-cluster#run-it`,
  tests: `${REPO}/tree/main/projects/redis-cluster#failures-under-traffic-what-stops-for-how-long-what-is-lost`,
};
const FAULTS = { "kill-primary": "kill", "partition-primary": "partition", "zone-down": "zone" };

/** The first node, other than `gone`, that is a primary after t but was not at t: the
 * replica promoted by a failover. */
function promotedAfter(rec, t, gone = []) {
  const list = nodes(rec).filter((n) => !gone.includes(n.name) && roleAt(rec, n.instance, t) !== "primary");
  for (let s = t; s <= rec.duration; s += rec.step || 1) {
    const node = list.find((n) => roleAt(rec, n.instance, s) === "primary");
    if (node) return { name: node.name, t: s };
  }
  return null;
}

export function chapters(rec) {
  const run = rec.run || {};
  const board = run.scoreboard || {};
  const events = timeline(rec);
  const after = (kind, t = -Infinity) => events.find((e) => e.kind === kind && e.t >= t);
  const secs = (x) => (x === null || x === undefined ? null : x >= 10 ? Math.round(x) : Math.round(x * 10) / 10);
  const cap = run.db?.cap ?? board.database?.cap ?? null;
  const redirects = board.redirects ? Object.values(board.redirects) : [run.redirects || {}];
  const count = (kind) => redirects.reduce((a, r) => a + (r[kind] || 0), 0);
  const lost = Object.values(board.writes?.lost || {}).reduce((a, n) => a + n, 0);
  const out = [];

  const start = after("run_started");
  out.push({ id: "storm", t: 0, watch: ["reads", "tiles"], skip: run.wait === false ? ["solution2"] : [],
    vars: { seconds: run.seconds ?? start?.seconds ?? null, cap } });

  const move = after("reshard");
  if (move) {
    const done = after("reshard_done", move.t);
    const failed = after("reshard_failed", move.t);
    const id = done ? `reshard_${move.method === "atomic" ? "atomic" : "legacy"}` : "reshard_failed";
    out.push({ id, t: move.t, watch: ["slots", "redirects"], vars: {
      count: move.last - move.first + 1, first: move.first, last: move.last,
      source: move.source, target: move.target, keys: done?.keys ?? null, s: secs(done?.seconds ?? null),
      ask: count("ask"), moved: count("moved"), lost, why: failed?.error || "" } });
  }

  for (const event of events.filter((e) => FAULTS[e.kind])) {
    const gone = event.node ? [event.node] : nodes(rec).filter((n) => n.az === event.az).map((n) => n.name);
    const promoted = promotedAfter(rec, event.t, gone);
    const shard = event.shard || null;
    const wrong = run.placement === "wrong";
    const id = event.kind === "zone-down" && wrong ? "zone_wrong" : FAULTS[event.kind];
    out.push({ id, t: event.t, watch: ["nodes", "reads", "writes"],
      skip: promoted ? [] : ["solution2"], vars: {
        shard: shard ?? "?", node: event.node ?? "?", zone: zoneName(event.az), cap,
        promoted: promoted?.name ?? "?", failover: promoted ? secs(promoted.t - event.t) : null,
        outage: shard ? secs(board.outage_seconds?.[shard] ?? null) : null,
        lost, lostConfirmed: board.writes?.lost_confirmed ?? null } });
  }

  const ended = after("run_ended");
  if (ended && run.scoreboard) {
    const reads = board.reads || {};
    out.push({ id: board.passed ? "score" : "score_failed", t: ended.t, watch: ["score"], vars: {
      acked: board.writes?.acknowledged ?? null, confirmed: board.writes?.confirmed ?? null,
      lost, lostConfirmed: board.writes?.lost_confirmed ?? null,
      hit: percent(board.hit_ratio ?? null), peak: board.database?.peak_in_flight ?? null, cap,
      shed: reads.shed ?? 0, limited: board.limiter?.limited ?? 0, failOpen: board.limiter?.fail_open ?? 0,
      failed: Object.values(board.checks || {}).filter((ok) => !ok).length } });
  }
  return out.sort((a, b) => a.t - b.t);
}

/** The chapter on screen at t: the last one that has started. */
export function chapterAt(list, t) {
  let index = 0;
  list.forEach((c, i) => { if (c.t <= t + 1e-6) index = i; });
  return index;
}

/** The first chapter whose start the playhead crossed going from `from` to `to`, if any. */
export function crossed(list, from, to) {
  return list.find((c) => c.t > from + 1e-6 && c.t <= to + 1e-6) || null;
}

/** "a [[key|label]] b" -> [{text: "a "}, {term: "key", text: "label"}, {text: " b"}]. A term
 * without a label shows the glossary's name for it. */
export function terms(text, lang = "en") {
  const parts = [];
  let last = 0;
  for (const match of String(text).matchAll(/\[\[(\w+)(?:\|([^\]]+))?\]\]/g)) {
    if (match.index > last) parts.push({ text: text.slice(last, match.index) });
    parts.push({ term: match[1], text: match[2] ?? tr(lang, `glossary.${match[1]}.name`) });
    last = match.index + match[0].length;
  }
  if (last < text.length) parts.push({ text: text.slice(last) });
  return parts;
}

export const TEXT = {
  pt: {
    lang: "English",
    title: "Redis Cluster: tempestade de tráfego",
    lead: "Leituras e escritas batem num Redis Cluster de 6 nós em 3 zonas de disponibilidade enquanto alguém derruba um primário, corta um nó da rede, desliga uma zona inteira ou muda slots de shard com o tráfego no ar. O cache fica na frente de um Postgres lento; quando o Redis não responde, a leitura vai ao banco, que aceita no máximo 4 leituras ao mesmo tempo. No fim, o placar confere o que tinha que valer.",
    modeReplay: "Replay de uma execução real gravada",
    modeSample: "Replay de uma execução gravada (exemplo do repositório)",
    modeLive: "Ao vivo",
    play: "Tocar", pause: "Pausar", resume: "Continuar", speed: "Velocidade", time: "Tempo",
    seconds: "{n} s",
    tileReads: "Leituras por segundo",
    tileCache: "Respondidas pelo cache",
    tileDatabase: "Ao banco, por segundo",
    tileShed: "Recusadas pelo limite do banco, por segundo",
    tileWrites: "Escritas aceitas por segundo",
    tileFailed: "Escritas recusadas por segundo",
    tileP99: "Tempo de leitura (p99)",
    tileNodes: "Nós no ar",
    tileDb: "Leituras no banco ao mesmo tempo (pico / limite)",
    chartReads: "Leituras por segundo, por resultado",
    chartWrites: "Escritas aceitas por segundo, por shard",
    chartLatency: "Tempo de leitura, em milissegundos",
    chartNodes: "Papel de cada nó ao longo do tempo",
    chartSlots: "Slots servidos por cada primário",
    chartRedirects: "Redirecionamentos seguidos pelas escritas, por segundo",
    slotsNote: "Os 16.384 slots se dividem entre os primários. Mover slots leva junto as chaves deles. No jeito antigo (SETSLOT + MIGRATE) uma escrita que chega a uma chave que já saiu recebe ASK e vai ao destino; no atômico (CLUSTER MIGRATESLOTS, Valkey 9) o destino só assume quando tem tudo, e os clientes recebem um MOVED.",
    redirects: { ask: "ASK (a chave já saiu)", moved: "MOVED (o slot tem novo dono)", tryagain: "TRYAGAIN" },
    nodesNote: "Cada shard tem um primário e uma réplica. Na distribuição certa a réplica fica em outra zona: quando o primário cai, ela assume.",
    readsNote: "Os dois produtos mais lidos caem no shard B: ele atende quase metade das leituras, embora tenha um terço dos slots. Quando B cai, essas leituras vão ao banco, que aceita 4 por vez e recusa o resto na hora.",
    outcomes: { cache: "cache", database: "banco (cache vazio)", fallback: "banco (Redis fora)",
      shed: "recusadas (banco no limite)", limited: "acima do limite do usuário" },
    roles: { primary: "primário", replica: "réplica", alone: "vê o cluster fora do ar", down: "fora do ar" },
    failedWrites: "recusadas (todos os shards)",
    shard: "shard {n}",
    scoreTitle: "Placar",
    scorePending: "O placar aparece quando a execução termina e o cluster volta ao normal.",
    passed: "passou", failed: "falhou",
    countAcked: "escritas aceitas", countConfirmed: "confirmadas por uma réplica (WAIT 1)",
    countLost: "aceitas e depois perdidas", countLostConfirmed: "confirmadas e depois perdidas",
    countOutage: "shards recusando escritas", countHit: "leituras respondidas pelo cache",
    countDb: "leituras no banco", countPeak: "leituras no banco ao mesmo tempo (pico / limite)", countShed: "recusadas pelo limite do banco",
    countFailOpen: "liberadas sem Redis pelo limitador",
    countReshard: "slots movidos de B para C ({method})", countReshardValue: "{keys} chaves em {s} s",
    countAsk: "ASK seguidos pelas escritas", countMoved: "MOVED seguidos pelas escritas",
    methods: { legacy: "jeito antigo", atomic: "atômico" },
    checks: [
      [/^no confirmed write lost$/, "nenhuma escrita confirmada foi perdida"],
      [/^no write lost while the slots moved$/, "nenhuma escrita perdida enquanto os slots mudavam"],
      [/^the database never had more than (\d+) reads at once$/, "o banco nunca teve mais de $1 leituras ao mesmo tempo"],
      [/^no read failed with an error$/, "nenhuma leitura falhou com erro"],
      [/^every node back$/, "todos os nós de volta"],
      [/^each primary where the (right|wrong) placement puts it$/, "cada primário onde a distribuição manda"],
    ],
    tableTitle: "Valores neste instante (tabela)",
    tableWhat: "Medida", tableValue: "Valor",
    liveTitle: "Rodar ao vivo",
    liveIntro: "60 s de leituras e escritas nesta máquina. Uma execução por vez: quem chega depois assiste ao vivo.",
    placement: "Distribuição das réplicas",
    placementRight: "certa: réplica em outra zona",
    placementWrong: "errada: réplica na mesma zona",
    reform: "Trocar a distribuição recria o cluster (uns 10 s).",
    start: "Começar", starting: "Começando…",
    preparing: "Recriando o cluster com a distribuição escolhida…",
    restoring: "Fim da carga: desfazendo a falha e conferindo as escritas…",
    watching: "Outra pessoa está rodando uma execução agora. Você está assistindo ao vivo.",
    yourRun: "Esta execução é sua. Quebre o cluster:",
    killPrimary: "Derrubar o primário do shard B",
    partitionPrimary: "Cortar o primário do shard B da rede",
    zoneDown: "Derrubar a AZ-b inteira",
    reshardLegacy: "Mover 1.000 slots de B para C (jeito antigo)",
    reshardAtomic: "Mover 1.000 slots de B para C (atômico)",
    heal: "Religar tudo",
    faultNote: "Uma falha por vez. Tudo volta sozinho em 60 s, e ao fim da execução. Os slots mudam uma vez por execução, com todos os nós no ar, e voltam no fim.",
    stop: "Parar",
    failedStart: "Não foi possível começar: {why}",
    loading: "Carregando…",
    noRecording: "Nenhuma gravação encontrada.",
    events: { formed: "cluster recriado", run_started: "início", "kill-primary": "primário {shard} derrubado",
      "partition-primary": "primário {shard} isolado", "zone-down": "{zone} fora", heal: "religado",
      reshard: "slots saindo de B ({method})", reshard_done: "slots em C", reshard_failed: "movimentação falhou",
      load_ended: "fim da carga", restored: "cluster de volta", run_ended: "fim" },
  },
  en: {
    lang: "Português",
    title: "Redis Cluster: traffic storm",
    lead: "Reads and writes hit a 6-node Redis Cluster across 3 availability zones while someone kills a primary, cuts a node off the network, takes a whole zone down or moves slots between shards under the traffic. The cache sits in front of a slow Postgres; when Redis does not answer, the read goes to the database, which takes at most 4 reads at once. At the end, the scoreboard checks what had to hold.",
    modeReplay: "Replay of a real recorded run",
    modeSample: "Replay of a recorded run (the repository's sample)",
    modeLive: "Live",
    play: "Play", pause: "Pause", resume: "Continue", speed: "Speed", time: "Time",
    seconds: "{n} s",
    tileReads: "Reads per second",
    tileCache: "Answered by the cache",
    tileDatabase: "To the database, per second",
    tileShed: "Refused by the database cap, per second",
    tileWrites: "Writes accepted per second",
    tileFailed: "Writes refused per second",
    tileP99: "Read time (p99)",
    tileNodes: "Nodes up",
    tileDb: "Database reads at once (peak / cap)",
    chartReads: "Reads per second, by outcome",
    chartWrites: "Writes accepted per second, by shard",
    chartLatency: "Read time, in milliseconds",
    chartNodes: "Each node's role over time",
    chartSlots: "Slots each primary serves",
    chartRedirects: "Redirects the writes followed, per second",
    slotsNote: "The 16,384 slots are split among the primaries. Moving slots takes their keys along. The legacy way (SETSLOT + MIGRATE), a write to a key that already left gets ASK and goes to the target; the atomic way (CLUSTER MIGRATESLOTS, Valkey 9), the target takes over only once it has everything, and clients get one MOVED.",
    redirects: { ask: "ASK (the key already left)", moved: "MOVED (the slot has a new owner)", tryagain: "TRYAGAIN" },
    nodesNote: "Each shard has a primary and a replica. With the right placement the replica sits in another zone: when the primary falls, it takes over.",
    readsNote: "The two most-read products land on shard B: it serves almost half the reads, though it has a third of the slots. When B falls, those reads go to the database, which takes 4 at a time and refuses the rest at once.",
    outcomes: { cache: "cache", database: "database (cache miss)", fallback: "database (Redis down)",
      shed: "refused (database at its cap)", limited: "over the user's limit" },
    roles: { primary: "primary", replica: "replica", alone: "sees the cluster down", down: "down" },
    failedWrites: "refused (all shards)",
    shard: "shard {n}",
    scoreTitle: "Scoreboard",
    scorePending: "The scoreboard appears when the run ends and the cluster is back to normal.",
    passed: "passed", failed: "failed",
    countAcked: "writes accepted", countConfirmed: "confirmed by a replica (WAIT 1)",
    countLost: "accepted, then lost", countLostConfirmed: "confirmed, then lost",
    countOutage: "shards refusing writes", countHit: "reads answered by the cache",
    countDb: "database reads", countPeak: "database reads at once (peak / cap)", countShed: "refused by the database cap",
    countFailOpen: "let through without Redis by the limiter",
    countReshard: "slots moved from B to C ({method})", countReshardValue: "{keys} keys in {s} s",
    countAsk: "ASKs the writes followed", countMoved: "MOVEDs the writes followed",
    methods: { legacy: "legacy", atomic: "atomic" },
    checks: [
      [/^no confirmed write lost$/, "no confirmed write lost"],
      [/^no write lost while the slots moved$/, "no write lost while the slots moved"],
      [/^the database never had more than (\d+) reads at once$/, "the database never had more than $1 reads at once"],
      [/^no read failed with an error$/, "no read failed with an error"],
      [/^every node back$/, "every node back"],
      [/^each primary where the (right|wrong) placement puts it$/, "each primary where the placement puts it"],
    ],
    tableTitle: "Values at this moment (table)",
    tableWhat: "Measure", tableValue: "Value",
    liveTitle: "Run it live",
    liveIntro: "60 s of reads and writes on this machine. One run at a time: whoever comes next watches it live.",
    placement: "Replica placement",
    placementRight: "right: replica in another zone",
    placementWrong: "wrong: replica in the same zone",
    reform: "Changing the placement re-forms the cluster (about 10 s).",
    start: "Start", starting: "Starting…",
    preparing: "Re-forming the cluster with the placement chosen…",
    restoring: "Load over: undoing the fault and checking the writes…",
    watching: "Someone else is running it now. You are watching live.",
    yourRun: "This run is yours. Break the cluster:",
    killPrimary: "Kill shard B's primary",
    partitionPrimary: "Cut shard B's primary off the network",
    zoneDown: "Take all of AZ-b down",
    reshardLegacy: "Move 1,000 slots from B to C (legacy)",
    reshardAtomic: "Move 1,000 slots from B to C (atomic)",
    heal: "Bring everything back",
    faultNote: "One fault at a time. Everything comes back by itself in 60 s, and when the run ends. Slots move once per run, with every node up, and go back at the end.",
    stop: "Stop",
    failedStart: "Could not start: {why}",
    loading: "Loading…",
    noRecording: "No recording found.",
    events: { formed: "cluster re-formed", run_started: "start", "kill-primary": "primary {shard} killed",
      "partition-primary": "primary {shard} cut off", "zone-down": "{zone} down", heal: "brought back",
      reshard: "slots leaving B ({method})", reshard_done: "slots on C", reshard_failed: "move failed",
      load_ended: "load ends", restored: "cluster back", run_ended: "end" },
  },
};

// The story's text: chapters, glossary and what each chart shows. [[key|label]] marks a
// glossary term; the page turns it into a button with the definition.
const STORY = {
  pt: {
    storyTitle: "A história desta execução",
    chapter: "Capítulo {n} de {total}",
    problem: "Problema", cause: "Causa", solution: "Solução", watch: "Repare em",
    pauseAt: "Pausar em cada capítulo", prev: "← Anterior", next: "Próximo →",
    glossaryTitle: "Glossário",
    helpLabel: "O que este gráfico mostra",
    recorded: "Gravado em {date}, execução {run}.",
    recordedAt: "Gravado de {commit} numa máquina {machine}.",
    linkCode: "Código", linkRun: "Rode você mesmo (make demo)", linkTests: "Testes de falha",
    tilesName: "os números do topo",
    story: {
      storm: {
        title: "A tempestade começa",
        problem: "{seconds} s de leituras e escritas num [[cluster|Redis Cluster]] de 6 nós em 3 [[az|zonas]]. Atrás do cache há um Postgres lento, que aceita no máximo {cap} leituras ao mesmo tempo.",
        cause: "Sem cache, cada leitura iria ao banco, e ele não aguentaria. E a carga não é uniforme: os dois produtos mais lidos caem no [[shard]] B, que recebe quase metade das leituras com um terço dos [[slot|slots]] ([[hotkey|chaves quentes]]).",
        solution: "[[cacheaside|Cache-aside]]: a leitura tenta o Redis e só vai ao banco se a chave faltar, com uma [[stampede|trava]] para que só uma leitura busque cada chave. Um [[limiter|limitador por usuário]] em Lua recusa o excesso antes de tudo.",
        solution2: "Cada escrita espera uma réplica confirmar ([[wait|WAIT 1]]).",
      },
      reshard_legacy: {
        title: "{count} slots mudam de B para C com tráfego",
        problem: "Para aliviar B, os slots {first}–{last} e as chaves deles passam para C enquanto as escritas continuam chegando.",
        cause: "Durante a mudança uma chave pode estar na origem ou já no destino. Um cliente que pergunta ao dono antigo por uma chave que já saiu não pode ouvir que ela não existe, nem escrever no lugar errado.",
        solution: "No jeito antigo ([[legacy|SETSLOT + MIGRATE]]) o dono antigo responde [[ask|ASK]] para cada chave que já saiu, e o cliente pergunta ao destino só daquela vez. No fim o slot muda de dono, e quem ainda pergunta a B recebe [[moved|MOVED]] e atualiza o mapa. {keys} chaves mudaram em {s} s; as escritas seguiram {ask} ASK e {moved} MOVED, e {lost} se perderam.",
      },
      reshard_atomic: {
        title: "{count} slots mudam de B para C com tráfego",
        problem: "Para aliviar B, os slots {first}–{last} e as chaves deles passam para C enquanto as escritas continuam chegando.",
        cause: "Durante a mudança uma chave pode estar na origem ou já no destino. Um cliente que pergunta ao dono antigo por uma chave que já saiu não pode ouvir que ela não existe, nem escrever no lugar errado.",
        solution: "No jeito atômico ([[migrateslots|CLUSTER MIGRATESLOTS]], Valkey 9) B envia os slots para C como faria com uma réplica, depois as escritas feitas no meio, pausa as escritas por um instante, e C assume. Os clientes só veem um [[moved|MOVED]]. {keys} chaves mudaram em {s} s; as escritas seguiram {ask} ASK e {moved} MOVED, e {lost} se perderam.",
      },
      reshard_failed: {
        title: "A mudança de slots falhou",
        problem: "Os slots {first}–{last} começaram a sair de B para C, e a mudança parou no meio.",
        cause: "Uma mudança precisa de todos os nós no ar; uma falha no meio deixa slots meio abertos.",
        solution: "No fim da execução os slots voltam ao shard planejado, do jeito atômico, e o placar confere que nenhuma escrita confirmada se perdeu.",
      },
      kill: {
        title: "O primário de {shard} cai",
        problem: "{node}, o [[primary|primário]] do shard {shard}, sai do ar no meio do tráfego. As escritas nas chaves de {shard} não têm onde gravar, e as leituras delas perdem o cache.",
        cause: "Os outros nós só dão {node} como morto depois do [[nodetimeout|node timeout]] (5 s): podia ser só uma rede lenta. Até lá, e até a eleição, ninguém atende os slots de {shard}.",
        solution: "Enquanto isso as leituras vão direto ao banco ([[breaker|disjuntor]]), que atende {cap} por vez e recusa o resto na hora ([[bulkhead]]) em vez de enfileirar e cair.",
        solution2: "A [[replica|réplica]] {promoted}, em outra zona, vence a eleição e vira primária ([[failover]]) em ~{failover} s; {shard} recusou escritas por {outage} s no total.",
      },
      partition: {
        title: "O primário de {shard} fica isolado",
        problem: "{node} perde o contato com os outros nós, mas os clientes ainda o alcançam.",
        cause: "Isolado, ele não sabe que perdeu: continua aceitando escritas até o [[nodetimeout|node timeout]], enquanto a maioria elege a réplica. Quando a rede volta, {node} vira réplica e descarta o que aceitou sozinho: a [[async|replicação é assíncrona]].",
        solution: "[[wait|WAIT 1]] não evita a perda, mas avisa: só conta como salva a escrita que uma réplica confirmou. Nesta execução, {lost} escritas aceitas se perderam, e {lostConfirmed} confirmadas.",
        solution2: "A réplica {promoted} assumiu em ~{failover} s.",
      },
      zone: {
        title: "A {zone} inteira cai",
        problem: "Os dois nós da {zone} saem do ar juntos: um primário e a réplica de outro shard.",
        cause: "Se a réplica de um shard morasse na mesma zona do primário, o shard sumiria inteiro, e com slots sem dono o cluster todo para de responder ([[clusterdown|CLUSTERDOWN]]).",
        solution: "Na distribuição certa cada réplica fica em outra zona, e todo slot continua com dono. Até a zona voltar, dois shards ficam com uma cópia só: em produção são duas réplicas por shard.",
        solution2: "A réplica {promoted} assumiu em ~{failover} s.",
      },
      zone_wrong: {
        title: "A {zone} inteira cai, com a distribuição errada",
        problem: "Os dois nós da {zone} saem do ar juntos. Nesta execução eles são um primário e a sua própria réplica.",
        cause: "O shard some inteiro. Com slots sem dono, e cluster-require-full-coverage yes, o cluster todo para de responder ([[clusterdown|CLUSTERDOWN]]), os outros shards incluídos.",
        solution: "É o que a distribuição certa evita: réplica sempre em outra zona. Aqui o cluster só volta quando a zona volta, e os nós voltam com os dados do disco.",
      },
      score: {
        title: "O placar: {lostConfirmed} escritas confirmadas perdidas",
        problem: "Falhas no meio de tráfego alto costumam custar dados e derrubar o banco que fica atrás do cache.",
        cause: "A replicação do Redis é [[async|assíncrona]], e um cache fora do ar manda as leituras para o banco de uma vez.",
        solution: "{acked} escritas aceitas, {confirmed} confirmadas por uma réplica, {lostConfirmed} delas perdidas. O cache respondeu {hit} das leituras; o banco nunca passou de {peak} leituras ao mesmo tempo, e {shed} foram recusadas na hora em vez de esperar. O [[limiter|limitador]] recusou {limited} pedidos e, sem Redis, liberou {failOpen} ([[failopen|falha aberta]]). No fim, a execução devolve os slots e cada primário ao seu lugar.",
      },
      score_failed: {
        title: "O placar: {failed} verificações falharam",
        problem: "Esta execução não passou em todas as verificações do placar.",
        cause: "Veja no placar quais falharam.",
        solution: "Uma gravação que falha não é publicada como exemplo; ela serve para investigar.",
      },
    },
    glossary: {
      cluster: { name: "Redis Cluster", text: "Vários nós Redis que dividem as chaves entre si. Cada nó sabe quem é dono de cada chave e manda o cliente ao nó certo." },
      slot: { name: "slot", text: "As chaves caem em 16.384 slots, pelo hash do nome. Cada primário é dono de uma faixa de slots; mover slots move as chaves." },
      shard: { name: "shard", text: "Um primário e suas réplicas, donos de uma parte dos slots. Aqui são 3 shards: A, B e C." },
      hotkey: { name: "chave quente", text: "Uma chave lida muito mais que as outras. Todo o tráfego dela cai num shard só, por mais que os slots estejam bem divididos." },
      az: { name: "zona de disponibilidade", text: "Um datacenter separado dentro de uma região da nuvem, com energia e rede próprias. Aqui são 3 zonas lógicas, dois nós em cada." },
      primary: { name: "primário", text: "O nó que aceita as escritas de um shard e as repassa às réplicas." },
      replica: { name: "réplica", text: "Cópia de um primário, em outro nó. Se o primário cai, uma réplica pode assumir." },
      failover: { name: "failover", text: "A troca do primário que caiu por uma réplica: a réplica pede votos aos outros primários e, com a maioria, assume os slots." },
      nodetimeout: { name: "node timeout", text: "Quanto tempo um nó pode ficar sem responder antes de os outros o darem como morto (aqui, 5 s). Menor detecta antes, mas erra mais com uma rede lenta." },
      async: { name: "replicação assíncrona", text: "O primário confirma a escrita ao cliente antes de a réplica recebê-la. Se ele cai nesse intervalo, a escrita se perde." },
      wait: { name: "WAIT", text: "Comando que espera até N réplicas terem recebido as escritas anteriores. Com WAIT 1, a escrita só é dada como salva quando uma réplica a tem." },
      cacheaside: { name: "cache-aside", text: "A aplicação lê do cache; se não acha, lê do banco e guarda o resultado no cache por um tempo (TTL)." },
      stampede: { name: "trava contra estouro", text: "Quando uma chave popular expira, só a leitura que pega a trava vai ao banco; as outras esperam o resultado no cache. Sem ela, cem leituras iriam ao banco de uma vez." },
      limiter: { name: "limitador", text: "Limite de pedidos por usuário, em janela deslizante, num script Lua: atômico, conta e registra numa ida só ao Redis." },
      failopen: { name: "falha aberta", text: "Sem Redis, o limitador deixa o pedido passar em vez de bloquear todo mundo, e conta quantos passaram assim." },
      bulkhead: { name: "bulkhead", text: "Um limite de leituras ao mesmo tempo no banco. Quem chega com o limite cheio é recusado na hora, em vez de esperar e derrubar o banco." },
      breaker: { name: "disjuntor", text: "Depois de um erro num shard, a leitura deixa de tentar aquele Redis por um segundo e vai direto ao banco; um teste por segundo vê se ele voltou." },
      ask: { name: "ASK", text: "Resposta do nó que está entregando um slot: esta chave já foi para o destino, pergunte lá só desta vez." },
      moved: { name: "MOVED", text: "Resposta de um nó que não é mais dono do slot: o dono agora é outro; o cliente atualiza o mapa e não volta a perguntar ali." },
      legacy: { name: "SETSLOT + MIGRATE", text: "O jeito antigo de mover slots: marca o slot como saindo e entrando, move as chaves uma a uma e depois avisa todos os primários do novo dono." },
      migrateslots: { name: "CLUSTER MIGRATESLOTS", text: "O jeito atômico (Valkey 9): a origem envia os slots como numa sincronização de réplica, e o destino só assume quando tem tudo." },
      clusterdown: { name: "CLUSTERDOWN", text: "Erro de um cluster com algum slot sem dono: por padrão, ele para de atender todas as chaves, não só as daquele slot." },
      p99: { name: "p99", text: "99% das leituras levaram até esse tempo; só 1% levou mais." },
    },
    help: {
      nodes: "Uma faixa por nó, agrupada por zona: azul é primário, verde é réplica, hachurado é um nó que vê o cluster fora do ar, vermelho é fora do ar.",
      reads: "O que aconteceu com cada leitura: respondida pelo cache, pelo banco (cache vazio ou Redis fora), recusada pelo limite do banco, ou acima do limite do usuário.",
      writes: "Escritas aceitas por segundo em cada shard. Uma linha que vai a zero é um shard sem primário.",
      latency: "Quanto uma leitura levou. p50: metade das leituras; p99: quase todas.",
      slots: "Quantos dos 16.384 slots cada primário atende. Uma linha que sobe enquanto outra desce é uma mudança de slots.",
      redirects: "Quantas vezes por segundo uma escrita foi mandada a outro nó: ASK durante uma mudança, MOVED depois dela ou de um failover.",
      score: "Verificações no fim: cada escrita aceita é lida de volta, e os limites do banco são conferidos.",
    },
  },
  en: {
    storyTitle: "The story of this run",
    chapter: "Chapter {n} of {total}",
    problem: "Problem", cause: "Cause", solution: "Solution", watch: "Look at",
    pauseAt: "Pause at each chapter", prev: "← Previous", next: "Next →",
    glossaryTitle: "Glossary",
    helpLabel: "What this chart shows",
    recorded: "Recorded on {date}, run {run}.",
    recordedAt: "Recorded from {commit} on a {machine} machine.",
    linkCode: "Code", linkRun: "Run it yourself (make demo)", linkTests: "Failure tests",
    tilesName: "the numbers at the top",
    story: {
      storm: {
        title: "The storm starts",
        problem: "{seconds} s of reads and writes on a 6-node [[cluster|Redis Cluster]] across 3 [[az|zones]]. Behind the cache sits a slow Postgres that takes at most {cap} reads at once.",
        cause: "Without a cache every read would go to the database, and it would not cope. And the load is uneven: the two most-read products land on [[shard]] B, which gets almost half the reads with a third of the [[slot|slots]] ([[hotkey|hot keys]]).",
        solution: "[[cacheaside|Cache-aside]]: a read tries Redis and goes to the database only on a miss, with a [[stampede|lock]] so that one read loads each key. A [[limiter|per-user limiter]] in Lua refuses the excess before anything else.",
        solution2: "Each write waits for a replica to confirm it ([[wait|WAIT 1]]).",
      },
      reshard_legacy: {
        title: "{count} slots move from B to C under traffic",
        problem: "To relieve B, slots {first}–{last} and their keys move to C while writes keep arriving.",
        cause: "During the move a key may be on the source or already on the target. A client asking the old owner for a key that already left must not hear that it does not exist, nor write in the wrong place.",
        solution: "The legacy way ([[legacy|SETSLOT + MIGRATE]]), the old owner answers [[ask|ASK]] for each key that already left, and the client asks the target just that once. At the end the slot changes owner, and whoever still asks B gets [[moved|MOVED]] and updates its map. {keys} keys moved in {s} s; the writes followed {ask} ASKs and {moved} MOVEDs, and {lost} were lost.",
      },
      reshard_atomic: {
        title: "{count} slots move from B to C under traffic",
        problem: "To relieve B, slots {first}–{last} and their keys move to C while writes keep arriving.",
        cause: "During the move a key may be on the source or already on the target. A client asking the old owner for a key that already left must not hear that it does not exist, nor write in the wrong place.",
        solution: "The atomic way ([[migrateslots|CLUSTER MIGRATESLOTS]], Valkey 9), B sends the slots to C as it would to a replica, then the writes made meanwhile, pauses writes for a moment, and C takes over. Clients see only one [[moved|MOVED]]. {keys} keys moved in {s} s; the writes followed {ask} ASKs and {moved} MOVEDs, and {lost} were lost.",
      },
      reshard_failed: {
        title: "The slot move failed",
        problem: "Slots {first}–{last} started leaving B for C, and the move stopped halfway.",
        cause: "A move needs every node up; a failure in the middle leaves slots half open.",
        solution: "At the end of the run the slots go back to their planned shard, the atomic way, and the scoreboard checks that no confirmed write was lost.",
      },
      kill: {
        title: "Shard {shard}'s primary dies",
        problem: "{node}, the [[primary]] of shard {shard}, goes down mid-traffic. Writes to {shard}'s keys have nowhere to go, and reads of them lose the cache.",
        cause: "The other nodes count {node} as dead only after the [[nodetimeout|node timeout]] (5 s): it might just be a slow network. Until then, and until the election, nobody serves {shard}'s slots.",
        solution: "Meanwhile reads go straight to the database ([[breaker|circuit breaker]]), which takes {cap} at a time and refuses the rest at once ([[bulkhead]]) instead of queuing and falling over.",
        solution2: "The [[replica]] {promoted}, in another zone, wins the election and becomes primary ([[failover]]) in ~{failover} s; {shard} refused writes for {outage} s in all.",
      },
      partition: {
        title: "Shard {shard}'s primary is cut off",
        problem: "{node} loses contact with the other nodes, but clients can still reach it.",
        cause: "Cut off, it cannot tell it has lost: it keeps accepting writes until the [[nodetimeout|node timeout]], while the majority elects the replica. When the network heals, {node} becomes a replica and drops what it accepted alone: [[async|replication is asynchronous]].",
        solution: "[[wait|WAIT 1]] does not prevent the loss, it tells you: only a write a replica confirmed counts as saved. In this run {lost} accepted writes were lost, and {lostConfirmed} confirmed ones.",
        solution2: "The replica {promoted} took over in ~{failover} s.",
      },
      zone: {
        title: "All of {zone} goes down",
        problem: "Both nodes in {zone} go down together: a primary and the replica of another shard.",
        cause: "If a shard's replica lived in its primary's zone, the shard would vanish whole, and with slots unowned the whole cluster stops answering ([[clusterdown|CLUSTERDOWN]]).",
        solution: "With the right placement each replica sits in another zone, and every slot keeps an owner. Until the zone returns, two shards run on a single copy: production runs two replicas per shard.",
        solution2: "The replica {promoted} took over in ~{failover} s.",
      },
      zone_wrong: {
        title: "All of {zone} goes down, with the wrong placement",
        problem: "Both nodes in {zone} go down together. In this run they are a primary and its own replica.",
        cause: "The shard vanishes whole. With slots unowned, and cluster-require-full-coverage yes, the whole cluster stops answering ([[clusterdown|CLUSTERDOWN]]), the other shards included.",
        solution: "That is what the right placement avoids: a replica always in another zone. Here the cluster returns only when the zone does, and the nodes come back with their data from disk.",
      },
      score: {
        title: "The scoreboard: {lostConfirmed} confirmed writes lost",
        problem: "Failures under heavy traffic usually cost data and take down the database behind the cache.",
        cause: "Redis replication is [[async|asynchronous]], and a cache that is down sends every read to the database at once.",
        solution: "{acked} writes accepted, {confirmed} confirmed by a replica, {lostConfirmed} of those lost. The cache answered {hit} of the reads; the database never had more than {peak} reads at once, and {shed} were refused at once instead of waiting. The [[limiter]] refused {limited} requests and, without Redis, let {failOpen} through ([[failopen|fail open]]). At the end, the run puts the slots and each primary back in place.",
      },
      score_failed: {
        title: "The scoreboard: {failed} checks failed",
        problem: "This run did not pass every check on the scoreboard.",
        cause: "The scoreboard shows which ones failed.",
        solution: "A failing recording is not published as the example; it is kept to investigate.",
      },
    },
    glossary: {
      cluster: { name: "Redis Cluster", text: "Several Redis nodes that split the keys among them. Each node knows who owns each key and sends the client to the right node." },
      slot: { name: "slot", text: "Keys fall into 16,384 slots, by a hash of the name. Each primary owns a range of slots; moving slots moves the keys." },
      shard: { name: "shard", text: "A primary and its replicas, owners of a share of the slots. Here there are 3 shards: A, B and C." },
      hotkey: { name: "hot key", text: "A key read far more than the others. All its traffic lands on one shard, however evenly the slots are split." },
      az: { name: "availability zone", text: "A separate data center within a cloud region, with its own power and network. Here there are 3 logical zones, two nodes in each." },
      primary: { name: "primary", text: "The node that takes a shard's writes and passes them on to the replicas." },
      replica: { name: "replica", text: "A copy of a primary on another node. If the primary dies, a replica can take over." },
      failover: { name: "failover", text: "Replacing a dead primary with a replica: the replica asks the other primaries for votes and, with a majority, takes over the slots." },
      nodetimeout: { name: "node timeout", text: "How long a node may go silent before the others count it as dead (here, 5 s). Shorter detects sooner but misfires more on a slow network." },
      async: { name: "asynchronous replication", text: "The primary confirms a write to the client before the replica has it. If the primary dies in between, the write is lost." },
      wait: { name: "WAIT", text: "A command that waits until N replicas have received the previous writes. With WAIT 1, a write counts as saved only once a replica has it." },
      cacheaside: { name: "cache-aside", text: "The application reads the cache; on a miss it reads the database and keeps the result in the cache for a while (TTL)." },
      stampede: { name: "stampede lock", text: "When a popular key expires, only the read that takes the lock goes to the database; the others wait for the result in the cache. Without it, a hundred reads would hit the database at once." },
      limiter: { name: "limiter", text: "A per-user request limit over a sliding window, in a Lua script: atomic, it counts and records in one trip to Redis." },
      failopen: { name: "fail open", text: "Without Redis, the limiter lets the request through instead of blocking everyone, and counts how many passed that way." },
      bulkhead: { name: "bulkhead", text: "A cap on reads at once in the database. A read that finds it full is refused at once, instead of waiting and taking the database down." },
      breaker: { name: "circuit breaker", text: "After an error on a shard, reads stop trying that Redis for a second and go straight to the database; one probe a second checks whether it is back." },
      ask: { name: "ASK", text: "The answer of a node handing a slot over: this key has already gone to the target, ask there just this once." },
      moved: { name: "MOVED", text: "The answer of a node that no longer owns the slot: another node does now; the client updates its map and stops asking here." },
      legacy: { name: "SETSLOT + MIGRATE", text: "The legacy way to move slots: mark the slot as leaving and arriving, move the keys one by one, then tell every primary the new owner." },
      migrateslots: { name: "CLUSTER MIGRATESLOTS", text: "The atomic way (Valkey 9): the source sends the slots as in a replica sync, and the target takes over only once it has everything." },
      clusterdown: { name: "CLUSTERDOWN", text: "The error of a cluster with an unowned slot: by default it stops serving every key, not only that slot's." },
      p99: { name: "p99", text: "99% of reads took up to this long; only 1% took longer." },
    },
    help: {
      nodes: "One lane per node, grouped by zone: blue is primary, green is replica, hatched is a node that sees the cluster down, red is down.",
      reads: "What happened to each read: answered by the cache, by the database (a miss, or Redis down), refused by the database cap, or over the user's limit.",
      writes: "Writes accepted per second on each shard. A line that drops to zero is a shard without a primary.",
      latency: "How long a read took. p50: half the reads; p99: nearly all.",
      slots: "How many of the 16,384 slots each primary serves. One line rising while another falls is a slot move.",
      redirects: "How many times a second a write was sent to another node: ASK during a move, MOVED after it or after a failover.",
      score: "Checks at the end: every accepted write is read back, and the database limits are checked.",
    },
  },
};
for (const lang of ["pt", "en"]) Object.assign(TEXT[lang], STORY[lang]);

/** Text in `lang`, with {name} placeholders filled; dotted keys reach nested tables. */
export function tr(lang, key, vars = {}) {
  const pick = (table) => key.split(".").reduce((node, part) => node?.[part], table);
  const text = pick(TEXT[lang]) ?? pick(TEXT.en) ?? key;
  return String(text).replace(/\{(\w+)\}/g, (_, name) =>
    typeof vars[name] === "number" ? format(vars[name], Number.isInteger(vars[name]) ? 0 : 1)
      : String(vars[name] ?? ""));
}

/** A scoreboard check (the storm's English sentence) in `lang`; unknown ones as they are. */
export function checkText(lang, check) {
  for (const [pattern, text] of TEXT[lang].checks) {
    if (pattern.test(check)) return check.replace(pattern, text);
  }
  return check;
}
