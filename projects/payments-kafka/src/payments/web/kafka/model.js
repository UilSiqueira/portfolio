// What the page shows at second t of a run, from a recording (recording.py's format):
// pure functions, no DOM, so `node --test` checks them. A live run arrives in the same
// format, growing.

export const GROUPS = ["orchestrator", "stock", "payment", "fulfillment", "notice"];
export const STEPS = ["reserve_stock", "authorize_payment", "capture_payment", "issue_invoice",
  "create_label", "notify_customer", "release_stock", "cancel_authorization"];
export const PIVOT = "capture_payment";
export const SLOTS = 8; // categorical colors; a 9th consumer is drawn in gray
export const MILESTONES = ["run_started", "scaled", "killed", "zone_down", "zone_up", "load_ended",
  "run_ended"];

/** The value at time t: the last point at or before t, if it is recent (a series that
 * stopped, like a partition's old owner, has no value). */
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

export function maxValue(list) {
  let max = 0;
  for (const s of list) for (const [, v] of s.values) if (v !== null && v > max) max = v;
  return max;
}

/** Consumers named C1, C2... in the order they first owned a partition; the first 8
 * keep a color slot each for the whole run (color follows the consumer). */
export function consumerNames(rec) {
  const first = new Map();
  for (const s of rec.series.partition_owner || []) {
    const start = s.values.length ? s.values[0][0] : Infinity;
    const owner = s.labels.owner;
    if (!first.has(owner) || start < first.get(owner)) first.set(owner, start);
  }
  const ordered = [...first.entries()].sort((a, b) => a[1] - b[1] || (a[0] < b[0] ? -1 : 1));
  return new Map(ordered.map(([owner], i) => [owner,
    { name: `C${i + 1}`, slot: i < SLOTS ? i + 1 : null }]));
}

/** Who owned partition p, as [{from, to, owner}] (gaps: nobody, during a rebalance). */
export function ownerSegments(rec, partition, step = rec.step || 1) {
  const segments = [];
  for (const s of series(rec, "partition_owner", { partition: String(partition) })) {
    let current = null;
    for (const [t] of s.values) {
      if (current && t - current.to <= step * 2.5) { current.to = t; continue; }
      if (current) segments.push(current);
      current = { from: t, to: t, owner: s.labels.owner };
    }
    if (current) segments.push(current);
  }
  return segments.sort((a, b) => a.from - b.from);
}

export function ownerAt(rec, partition, t) {
  for (const seg of ownerSegments(rec, partition)) {
    if (seg.from <= t && t <= seg.to + (rec.step || 1)) return seg.owner;
  }
  return null;
}

export function partitions(rec) {
  return [...new Set((rec.series.lag_by_partition || []).map((s) => s.labels.partition))]
    .sort((a, b) => Number(a) - Number(b));
}

/** The run's events in seconds from its start, oldest first. */
export function timeline(rec) {
  const start = rec.started_at;
  return (rec.events || []).map((e) => ({ ...e, t: Math.max(0, e.at - start) }))
    .sort((a, b) => a.t - b.t);
}

/** The headline numbers at time t. */
export function tiles(rec, t) {
  const brokers = rec.series.brokers_up || [];
  return {
    ordersIn: sumAt(rec.series.orders_in || [], t),
    settled: sumAt(rec.series.settled || [], t),
    paymentLag: sumAt(series(rec, "lag_by_group", { group: "payment" }), t),
    consumers: sumAt(series(rec, "consumers", { consumer: "payment" }), t),
    chargeP99: sumAt(rec.series.time_to_charge_p99 || [], t),
    deadLetters: sumAt(rec.series.dead_letters || [], t),
    brokersUp: sumAt(brokers, t),
    brokersTotal: brokers.length,
    minIsr: sumAt(rec.series.min_isr || [], t),
  };
}

export function stepsAt(rec, t) {
  return STEPS.map((step) => ({ step, value: sumAt(series(rec, "in_flight", { step }), t) ?? 0 }));
}

/** A run has a scoreboard only once every order has settled. */
export function isFinished(rec) {
  return Boolean(rec.run && rec.run.scoreboard);
}

/** "az-b" -> "AZ-b"; empty for no zone. */
export function zoneName(az) {
  return az ? `AZ-${String(az).replace(/^az-/, "")}` : "";
}

export function format(value, digits = 0, locale = undefined) {
  if (value === null || value === undefined || Number.isNaN(value)) return "–";
  return Number(value).toLocaleString(locale, { maximumFractionDigits: digits,
    minimumFractionDigits: digits });
}

/** A round upper bound for an axis: 1, 2 or 5 times a power of ten. */
export function niceMax(value) {
  if (!(value > 0)) return 1;
  const power = 10 ** Math.floor(Math.log10(value));
  for (const m of [1, 2, 5, 10]) if (value <= m * power) return m * power;
  return 10 * power;
}

/** One list of [t, value] from several series, summed per timestamp (e.g. settled by status). */
export function merged(list = []) {
  const sums = new Map();
  for (const s of list) for (const [t, v] of s.values) {
    if (v === null) continue;
    sums.set(t, (sums.get(t) ?? 0) + v);
  }
  return [...sums.entries()].sort((a, b) => a[0] - b[0]);
}

// The story: chapters tied to the run's events, each told as problem, cause and solution.
// The numbers in the text come from the recording, so a new recording tells its own story.

export const REPO = "https://github.com/UilSiqueira/portfolio";
export const LINKS = {
  code: `${REPO}/tree/main/projects/payments-kafka`,
  run: `${REPO}/tree/main/projects/payments-kafka#black-friday`,
  tests: `${REPO}/tree/main/projects/payments-kafka#chaos`,
};

/** The first point at or after t (within `within` seconds) that passes `ok`. */
function firstFrom(points, t, ok = () => true, within = Infinity) {
  return points.find(([s, v]) => s >= t && s - t <= within && ok(v)) || null;
}

export function chapters(rec) {
  const events = timeline(rec);
  const after = (kind, t = -Infinity, ok = () => true) => events.find((e) => e.kind === kind && e.t >= t && ok(e));
  const payLag = merged(series(rec, "lag_by_group", { group: "payment" }));
  const isr = merged(rec.series.min_isr);
  const replicas = Math.max(0, ...isr.map(([, v]) => v));
  const run = rec.run || {};
  const out = [];
  const secs = (x) => (x === null ? null : x >= 10 ? Math.round(x) : Math.round(x * 10) / 10);
  const inRate = merged(rec.series.orders_in).filter(([, v]) => v > 0);
  out.push({ id: "burst", t: 0, watch: ["flow", "lanes"], vars: {
    orders: run.orders ?? after("run_started")?.orders, seconds: run.seconds ?? after("run_started")?.seconds,
    rate: inRate.length ? Math.round(inRate.reduce((a, [, v]) => a + v, 0) / inRate.length) : null } });

  const down = after("zone_down");
  if (down) {
    // The leaders drop the dead replica from the ISR a few seconds later: read the lowest
    // ISR while the zone is down.
    const back = after("zone_up", down.t);
    const during = isr.filter(([s]) => s >= down.t && s <= (back ? back.t : Infinity));
    out.push({ id: "zone_down", t: down.t, watch: ["azs", "tiles"], vars: { zone: zoneName(down.zone),
      isr: during.length ? Math.min(...during.map(([, v]) => v)) : null, replicas } });
  }

  const scaled = after("scaled", 1);
  if (scaled) {
    // The pause: from the payment group giving its partitions up to the first new owner.
    const revoked = after("revoked", scaled.t - 0.5, (e) => e.group === "payment");
    const assigned = revoked && after("assigned", revoked.t, (e) => e.group === "payment");
    const lag = valueAt(payLag, scaled.t, 10) ?? firstFrom(payLag, scaled.t, () => true, 10)?.[1] ?? null;
    out.push({ id: "scaled", t: scaled.t, watch: ["lanes", "groups"], vars: {
      n: scaled.consumers, lag, partitions: partitions(rec).length,
      pause: assigned ? secs(assigned.t - revoked.t) : null } });
  }

  const killed = after("killed");
  if (killed) {
    const lost = after("revoked", killed.t, (e) => e.consumer === killed.consumer);
    const p = lost?.partitions?.[0];
    const taken = p === undefined ? null
      : after("assigned", killed.t, (e) => e.group === killed.group && (e.partitions || []).includes(p));
    const names = consumerNames(rec);
    out.push({ id: "killed", t: killed.t, watch: ["lanes"], vars: {
      p: p ?? "?", from: names.get(killed.consumer)?.name ?? "?",
      to: taken ? names.get(taken.consumer)?.name ?? "?" : "?",
      gap: taken ? secs(Math.max(taken.t - killed.t, 0)) : null } });
  }

  const ended = after("load_ended");
  if (ended) {
    const atEnd = valueAt(payLag, ended.t, 5);
    const empty = firstFrom(payLag, ended.t, (v) => v === 0);
    const drain = empty ? secs(empty[0] - ended.t) : null;
    const p99 = merged(rec.series.time_to_charge_p99);
    out.push({ id: "load_ended", t: ended.t, watch: ["flow", "charge", "groups"], vars: {
      peak: Math.max(0, ...payLag.map(([, v]) => v)),
      p99: p99.length ? secs(Math.max(...p99.map(([, v]) => v))) : null,
      inRate: out[0].vars.rate, drain,
      drainRate: drain && atEnd ? Math.round(atEnd / drain) : null } });
  }

  const up = after("zone_up");
  if (up) {
    const back = firstFrom(isr, up.t, (v) => v >= replicas);
    out.push({ id: "zone_up", t: up.t, watch: ["azs"], skip: back ? [] : ["solution2"],
      vars: { zone: zoneName(up.zone), back: back ? secs(back[0] - up.t) : null, replicas } });
  }

  const last = after("run_ended");
  const board = run.scoreboard;
  if (last && board) {
    const dead = merged(rec.series.dead_letters);
    out.push({ id: board.passed ? "run_ended" : "run_failed", t: last.t, watch: ["score"], vars: {
      sent: board.orders?.sent, completed: board.orders?.completed, cancelled: board.orders?.cancelled,
      charged: board.charged, twice: board.stripe?.orders_charged_twice ?? null,
      refunds: board.stripe?.refunds ?? null, dlq: dead.length ? dead[dead.length - 1][1] : 0,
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
    title: "Pagamentos com Kafka: Black Friday",
    lead: "Uma rajada de pedidos passa pela saga inteira: estoque, autorização, captura, NF-e, etiqueta e aviso. Quando a fila cresce, mais consumidores entram no grupo e o Kafka divide as partições entre eles. No fim, o placar confere que ninguém foi cobrado duas vezes.",
    modeReplay: "Replay de uma execução real gravada",
    modeSample: "Replay de uma execução gravada (exemplo do repositório)",
    modeLive: "Ao vivo",
    play: "Tocar", pause: "Pausar", resume: "Continuar", speed: "Velocidade", time: "Tempo",
    seconds: "{n} s",
    tileOrders: "Pedidos chegando por segundo",
    tileLag: "Comandos de pagamento na fila",
    tileConsumers: "Consumidores por serviço",
    tileCharge: "Do pedido à cobrança (p99)",
    tileDead: "Mensagens na DLQ",
    tileBrokers: "Brokers no ar",
    chartFlow: "Pedidos chegando e sagas terminadas, por segundo",
    seriesIn: "chegando", seriesSettled: "terminadas",
    chartLanes: "Comandos de pagamento na fila, por partição",
    lanesNote: "A faixa embaixo de cada partição tem a cor do consumidor dono dela. Com 6 partições, o 7º e o 8º consumidor ficam parados.",
    partition: "P{n}", nobody: "ninguém", laneScale: "altura de cada faixa: 0 a {n} comandos",
    chartGroups: "Mensagens na fila, por serviço",
    chartCharge: "Do pedido à cobrança, em segundos",
    chartSteps: "Sagas paradas em cada passo, neste instante",
    pivotNote: "ponto sem volta: depois da captura nada é estornado",
    azTitle: "Brokers por zona de disponibilidade (réplicas 3, mínimo em sincronia 2)",
    up: "no ar", down: "fora", minIsr: "Menor número de réplicas em sincronia: {n}",
    scoreTitle: "Placar de integridade",
    scorePending: "O placar aparece quando todos os pedidos terminam.",
    passed: "passou", failed: "falhou",
    countSent: "pedidos enviados", countCompleted: "concluídos", countCancelled: "cancelados (cartão recusado)",
    countCharged: "cobrados", countTwice: "cobrados duas vezes", countRefunds: "estornos",
    tableTitle: "Valores neste instante (tabela)",
    tableWhat: "Medida", tableValue: "Valor",
    liveTitle: "Rodar ao vivo",
    liveIntro: "Envia 600 pedidos em 60 s para esta máquina. Uma execução por vez: quem chega depois assiste ao vivo.",
    start: "Começar", starting: "Começando…",
    watching: "Outra pessoa está rodando uma execução agora. Você está assistindo ao vivo.",
    yourRun: "Esta execução é sua.",
    consumersLabel: "Consumidores por serviço: {n}",
    kill: "Derrubar um consumidor de pagamento",
    zoneDown: "Derrubar a {zone}",
    zoneUp: "Religar a {zone}",
    zoneStarting: "{zone} voltando…",
    zoneNote: "Desliga o broker da {zone}. Volta sozinho em 60 s, e ao fim da execução.",
    stop: "Parar de enviar",
    busy: "Já há uma execução em andamento.",
    failedStart: "Não foi possível começar: {why}",
    loading: "Carregando…",
    noRecording: "Nenhuma gravação encontrada.",
    events: { run_started: "início", scaled: "{n} consumidores", killed: "consumidor derrubado",
      zone_down: "{zone} fora", zone_up: "{zone} de volta", load_ended: "fim da rajada", run_ended: "fim" },
    groups: { orchestrator: "orquestrador", stock: "estoque", payment: "pagamento",
      fulfillment: "NF-e e etiqueta", notice: "aviso" },
    steps: { reserve_stock: "reservar estoque", authorize_payment: "autorizar pagamento",
      capture_payment: "capturar pagamento", issue_invoice: "emitir NF-e",
      create_label: "gerar etiqueta", notify_customer: "avisar o cliente",
      release_stock: "devolver estoque", cancel_authorization: "cancelar autorização" },
    checks: {
      "every order settled": "todo pedido terminou",
      "declined cards charged nothing": "cartão recusado não foi cobrado",
      "stock matches what was sold": "o estoque bate com o que foi vendido",
      "no order charged twice": "nenhum pedido cobrado duas vezes",
      "nothing refunded": "nada foi estornado",
      "Stripe and we agree on what was charged": "a Stripe e nós concordamos no que foi cobrado",
      "one invoice per order that has one": "uma NF-e por pedido",
      "one label per order that has one": "uma etiqueta por pedido",
    },
  },
  en: {
    lang: "Português",
    title: "Payments on Kafka: Black Friday",
    lead: "A burst of orders goes through the whole saga: stock, authorization, capture, invoice, shipping label and notice. When the queue grows, more consumers join the group and Kafka splits the partitions among them. At the end, the scoreboard checks that nobody was charged twice.",
    modeReplay: "Replay of a real recorded run",
    modeSample: "Replay of a recorded run (the repository's sample)",
    modeLive: "Live",
    play: "Play", pause: "Pause", resume: "Continue", speed: "Speed", time: "Time",
    seconds: "{n} s",
    tileOrders: "Orders arriving per second",
    tileLag: "Payment commands in the queue",
    tileConsumers: "Consumers per service",
    tileCharge: "Order to charge (p99)",
    tileDead: "Messages in the DLQ",
    tileBrokers: "Brokers up",
    chartFlow: "Orders arriving and sagas finished, per second",
    seriesIn: "arriving", seriesSettled: "finished",
    chartLanes: "Payment commands in the queue, per partition",
    lanesNote: "The strip under each partition takes the color of the consumer that owns it. With 6 partitions, the 7th and 8th consumers sit idle.",
    partition: "P{n}", nobody: "nobody", laneScale: "each lane's height: 0 to {n} commands",
    chartGroups: "Messages in the queue, per service",
    chartCharge: "Order to charge, in seconds",
    chartSteps: "Sagas waiting on each step, at this moment",
    pivotNote: "point of no return: nothing is refunded after the capture",
    azTitle: "Brokers per availability zone (3 replicas, at least 2 in sync)",
    up: "up", down: "down", minIsr: "Fewest in-sync replicas: {n}",
    scoreTitle: "Integrity scoreboard",
    scorePending: "The scoreboard appears when every order has finished.",
    passed: "passed", failed: "failed",
    countSent: "orders sent", countCompleted: "completed", countCancelled: "cancelled (card declined)",
    countCharged: "charged", countTwice: "charged twice", countRefunds: "refunds",
    tableTitle: "Values at this moment (table)",
    tableWhat: "Measure", tableValue: "Value",
    liveTitle: "Run it live",
    liveIntro: "Sends 600 orders in 60 s to this machine. One run at a time: whoever comes next watches it live.",
    start: "Start", starting: "Starting…",
    watching: "Someone else is running it now. You are watching live.",
    yourRun: "This run is yours.",
    consumersLabel: "Consumers per service: {n}",
    kill: "Kill a payment consumer",
    zoneDown: "Take down {zone}",
    zoneUp: "Bring {zone} back",
    zoneStarting: "{zone} coming back…",
    zoneNote: "Kills the broker in {zone}. It comes back by itself in 60 s, and when the run ends.",
    stop: "Stop sending",
    busy: "A run is already in progress.",
    failedStart: "Could not start: {why}",
    loading: "Loading…",
    noRecording: "No recording found.",
    events: { run_started: "start", scaled: "{n} consumers", killed: "consumer killed",
      zone_down: "{zone} down", zone_up: "{zone} back", load_ended: "burst ends", run_ended: "end" },
    groups: { orchestrator: "orchestrator", stock: "stock", payment: "payment",
      fulfillment: "invoice and label", notice: "notice" },
    steps: { reserve_stock: "reserve stock", authorize_payment: "authorize payment",
      capture_payment: "capture payment", issue_invoice: "issue invoice",
      create_label: "create label", notify_customer: "notify customer",
      release_stock: "release stock", cancel_authorization: "cancel authorization" },
    checks: {
      "every order settled": "every order finished",
      "declined cards charged nothing": "declined cards were not charged",
      "stock matches what was sold": "stock matches what was sold",
      "no order charged twice": "no order charged twice",
      "nothing refunded": "nothing refunded",
      "Stripe and we agree on what was charged": "Stripe and we agree on what was charged",
      "one invoice per order that has one": "one invoice per order",
      "one label per order that has one": "one label per order",
    },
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
      burst: {
        title: "A Black Friday começa",
        problem: "Chegam {orders} pedidos em {seconds} s, cerca de {rate} por segundo. Cada um passa pela [[saga]] inteira: estoque, autorização, captura, NF-e, etiqueta e aviso.",
        cause: "No começo há um só consumidor por serviço, dono de todas as [[partition|partições]]. Ele trata uma mensagem de cada vez, e a fila ([[lag]]) cresce.",
        solution: "Nos próximos capítulos o sistema perde uma zona inteira, ganha consumidores e perde um deles no meio da rajada. No fim, um placar confere cada cobrança.",
      },
      zone_down: {
        title: "{zone} cai no meio da rajada",
        problem: "O broker da {zone} sai do ar com pedidos chegando. Na nuvem, uma [[az|zona de disponibilidade]] inteira pode cair, e com ela tudo que roda lá. O cartão de brokers só muda alguns segundos depois: o Kafka espera a [[session|sessão]] do broker expirar antes de dá-lo como fora.",
        cause: "Se cada mensagem existisse só nesse broker, pedidos já confirmados ao cliente se perderiam, ou o sistema pararia de aceitar pedidos.",
        solution: "Cada partição tem {replicas} [[replica|réplicas]], uma por zona. O produtor grava com [[acks|acks=all]] e o tópico exige [[minisr|min.insync.replicas=2]]: uma gravação só é confirmada quando 2 réplicas a têm. Com uma zona fora, restam {isr} réplicas em sincronia ([[isr|ISR]]), e os pedidos continuam entrando sem perder nada confirmado.",
      },
      scaled: {
        title: "{n} consumidores entram no grupo",
        problem: "A fila de pagamentos chegou a {lag} comandos, e o tempo do pedido à cobrança cresce.",
        cause: "Um consumidor sozinho trata uma mensagem de cada vez; o resto espera.",
        solution: "Entram mais consumidores no mesmo [[group|grupo]]. O Kafka faz um [[rebalance|rebalanceamento]]: tira as partições do consumidor antigo e as divide, cada partição com um só dono. Por {pause} s algumas partições ficam sem dono (a tira colorida some). Com {partitions} partições, no máximo {partitions} consumidores trabalham ao mesmo tempo: um 7º ficaria parado.",
      },
      killed: {
        title: "Um consumidor de pagamento cai",
        problem: "{from}, dono da partição P{p}, é derrubado no meio de uma cobrança.",
        cause: "Em produção isso é um deploy, falta de memória ou uma máquina que some. O que ele leu e ainda não marcou como tratado ([[offset|commit do offset]]) volta para a fila.",
        solution: "O grupo percebe a saída e passa P{p} para {to} em {gap} s. As mensagens sem commit chegam de novo ao novo dono: a [[inbox]] descarta as que já foram tratadas, e a [[idem|chave de idempotência]] faz a Stripe devolver a mesma resposta em vez de cobrar outra vez.",
      },
      load_ended: {
        title: "A rajada termina; a fila esvazia",
        problem: "A fila de pagamentos chegou a {peak} comandos, e o [[p99]] do pedido à cobrança, a {p99} s.",
        cause: "Por que a fila cresceu mesmo com 6 consumidores? Nesta demo todos os serviços rodam num só processo, numa máquina pequena. Com ~{inRate} pedidos chegando por segundo, a CPU se divide entre todos os passos da saga. Quando a chegada para, a fila de pagamento cai ~{drainRate} por segundo.",
        solution: "Nada se perde esperando: os comandos estão gravados e replicados no Kafka. A fila zera {drain} s depois do fim da rajada. Em produção cada serviço roda nos seus próprios contêineres, e dá para escalar até o número de partições.",
      },
      zone_up: {
        title: "{zone} volta",
        problem: "O broker volta atrasado: tudo que foi gravado enquanto estava fora não está nele.",
        cause: "Uma réplica atrasada não pode contar para o [[isr|ISR]] antes de ter as mesmas mensagens que o líder.",
        solution: "Ele copia dos líderes o que perdeu e volta ao ISR sozinho, sem nada feito à mão.",
        solution2: "Em {back} s, o menor ISR voltou a {replicas}.",
      },
      run_ended: {
        title: "O placar: ninguém cobrado duas vezes",
        problem: "Com uma zona fora, um rebalanceamento e um consumidor derrubado, mensagens chegaram mais de uma vez e houve pausas.",
        cause: "O Kafka entrega cada mensagem pelo menos uma vez, não exatamente uma vez. Sem cuidado, isso vira cobrança dupla ou pedido perdido.",
        solution: "Cada serviço grava a mudança de estado e a próxima mensagem na mesma transação ([[outbox]]), descarta repetidas ([[inbox]]) e chama a Stripe com [[idem|chave de idempotência]]. A captura é o [[pivot|ponto sem volta]]: antes dela uma falha desfaz, depois a saga só segue em frente. Resultado: {sent} pedidos, {completed} concluídos, {cancelled} cartões recusados sem cobrança, {twice} cobranças duplas, {refunds} estornos, {dlq} mensagens na [[dlq|DLQ]].",
      },
      run_failed: {
        title: "O placar: {failed} verificações falharam",
        problem: "Esta execução não passou em todas as verificações do placar.",
        cause: "Veja no placar quais falharam.",
        solution: "Uma gravação que falha não é publicada como exemplo; ela serve para investigar.",
      },
    },
    glossary: {
      saga: { name: "saga", text: "Uma transação longa dividida em passos, cada um com sua ação de desfazer. Um orquestrador manda o próximo comando quando o anterior responde." },
      partition: { name: "partição", text: "Um pedaço de um tópico do Kafka. As mensagens de uma partição são lidas em ordem, por um consumidor do grupo de cada vez. Mais partições permitem mais consumidores em paralelo." },
      group: { name: "grupo de consumidores", text: "Consumidores que dividem as partições de um tópico: cada partição tem um só dono no grupo." },
      lag: { name: "lag", text: "A fila: quantas mensagens já estão na partição e ainda não foram tratadas pelo grupo." },
      rebalance: { name: "rebalanceamento", text: "Quando um consumidor entra ou sai, o grupo redistribui as partições. Com o modo cooperative-sticky, só param as partições que mudam de dono." },
      az: { name: "zona de disponibilidade", text: "Um datacenter separado dentro de uma região da nuvem, com energia e rede próprias. Aqui são 3 zonas lógicas, um broker em cada." },
      replica: { name: "réplica", text: "Cópia de uma partição em outro broker. Uma é a líder e recebe as gravações; as outras copiam dela." },
      isr: { name: "ISR", text: "In-sync replicas: as réplicas em dia com a líder. Só elas podem virar líder sem perder dados." },
      acks: { name: "acks=all", text: "O produtor só considera a mensagem gravada quando todas as réplicas em sincronia a receberam." },
      minisr: { name: "min.insync.replicas", text: "Com 2, o broker recusa gravações se houver menos de 2 réplicas em sincronia. Junto com acks=all, toda mensagem confirmada está em pelo menos 2 brokers." },
      offset: { name: "commit do offset", text: "O consumidor marca até onde já tratou a partição. O que foi lido e não teve commit é entregue de novo ao próximo dono." },
      inbox: { name: "inbox", text: "Tabela com o id de cada mensagem já tratada, gravada na mesma transação do efeito. Uma mensagem repetida é reconhecida e descartada." },
      outbox: { name: "outbox", text: "A mensagem a publicar é gravada no banco na mesma transação da mudança de estado; um relay a publica no Kafka depois. Nunca há estado salvo sem mensagem, nem mensagem sem estado." },
      idem: { name: "chave de idempotência", text: "Um identificador enviado com a chamada à Stripe. Repetir a chamada com a mesma chave devolve a mesma resposta, sem cobrar de novo." },
      pivot: { name: "ponto sem volta", text: "O passo depois do qual a saga não desfaz mais: aqui, a captura do pagamento. Falhas depois dele são repetidas até dar certo." },
      session: { name: "sessão", text: "Cada broker avisa o controlador de tempos em tempos que está vivo. Se os avisos param por mais que o tempo da sessão (alguns segundos), o controlador o dá como fora e passa a liderança das partições dele para outras réplicas." },
      p99: { name: "p99", text: "99% dos pedidos levaram até esse tempo; só 1% levou mais." },
      dlq: { name: "DLQ", text: "Dead letter queue: onde vão as mensagens que falharam em todas as tentativas, para alguém olhar. Zero quer dizer que nenhuma falhou de vez." },
    },
    help: {
      flow: "Pedidos criados e sagas terminadas, por segundo. Quando a chegada fica acima da saída, a fila cresce.",
      charge: "Quanto um pedido espera até ser cobrado. p50: metade dos pedidos levou até esse tempo; p99: quase todos.",
      lanes: "Uma faixa por partição do tópico de pagamentos. A área é a fila da partição; a tira embaixo tem a cor do consumidor dono. Sem tira: partição sem dono, durante um rebalanceamento.",
      groups: "A fila de cada serviço da saga. Quem fica para trás é o gargalo.",
      steps: "Quantas sagas esperam cada passo agora. ◆ marca o ponto sem volta.",
      azs: "Um broker por zona. Cada partição tem uma réplica em cada zona; embaixo, o menor número de réplicas em sincronia entre todas as partições.",
      score: "Verificações no fim da execução, comparando o nosso banco com os simuladores da Stripe, da NF-e e da transportadora.",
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
      burst: {
        title: "Black Friday starts",
        problem: "{orders} orders arrive in {seconds} s, about {rate} a second. Each goes through the whole [[saga]]: stock, authorization, capture, invoice, label and notice.",
        cause: "At first each service has one consumer, which owns every [[partition]]. It handles one message at a time, and the queue ([[lag]]) grows.",
        solution: "In the next chapters the system loses a whole zone, gains consumers and loses one of them mid-burst. At the end, a scoreboard checks every charge.",
      },
      zone_down: {
        title: "{zone} goes down mid-burst",
        problem: "The broker in {zone} goes down while orders keep arriving. In the cloud a whole [[az|availability zone]] can fail, and everything running in it. The brokers card changes a few seconds later: Kafka waits for the broker's [[session]] to expire before counting it as down.",
        cause: "If each message lived only on that broker, orders already confirmed to the customer would be lost, or the system would stop taking orders.",
        solution: "Each partition has {replicas} [[replica|replicas]], one per zone. The producer writes with [[acks|acks=all]] and the topic requires [[minisr|min.insync.replicas=2]]: a write is confirmed only when 2 replicas have it. With one zone down, {isr} replicas are still in sync ([[isr|ISR]]), so orders keep coming in and nothing confirmed is lost.",
      },
      scaled: {
        title: "{n} consumers join the group",
        problem: "The payment queue reached {lag} commands, and the time from order to charge is growing.",
        cause: "A single consumer handles one message at a time; the rest wait.",
        solution: "More consumers join the same [[group|group]]. Kafka runs a [[rebalance]]: it takes the partitions from the old consumer and splits them, each partition with a single owner. For {pause} s some partitions have no owner (the colored strip disappears). With {partitions} partitions, at most {partitions} consumers work at once: a 7th would sit idle.",
      },
      killed: {
        title: "A payment consumer dies",
        problem: "{from}, owner of partition P{p}, is killed in the middle of a charge.",
        cause: "In production that is a deploy, running out of memory or a machine that vanishes. What it read but had not yet marked as done ([[offset|offset commit]]) goes back to the queue.",
        solution: "The group notices and hands P{p} to {to} in {gap} s. The uncommitted messages reach the new owner again: the [[inbox]] drops those already handled, and the [[idem|idempotency key]] makes Stripe return the same answer instead of charging again.",
      },
      load_ended: {
        title: "The burst ends; the queue drains",
        problem: "The payment queue peaked at {peak} commands, and the [[p99]] from order to charge at {p99} s.",
        cause: "Why did the queue grow even with 6 consumers? In this demo every service runs in one process on a small machine. With ~{inRate} orders arriving per second, the CPU is shared by every step of the saga. Once arrivals stop, the payment queue falls ~{drainRate} a second.",
        solution: "Nothing is lost while waiting: the commands are stored and replicated in Kafka. The queue is empty {drain} s after the burst ends. In production each service runs in its own containers and scales up to the number of partitions.",
      },
      zone_up: {
        title: "{zone} comes back",
        problem: "The broker comes back behind: nothing written while it was down is on it.",
        cause: "A replica that is behind cannot count toward the [[isr|ISR]] until it has the same messages as the leader.",
        solution: "It copies what it missed from the leaders and rejoins the ISR by itself, with nothing done by hand.",
        solution2: "Within {back} s, the fewest in-sync replicas was back to {replicas}.",
      },
      run_ended: {
        title: "The scoreboard: nobody charged twice",
        problem: "With a zone down, a rebalance and a consumer killed, messages arrived more than once and there were pauses.",
        cause: "Kafka delivers each message at least once, not exactly once. Without care, that becomes a double charge or a lost order.",
        solution: "Each service writes its state change and the next message in the same transaction ([[outbox]]), drops repeats ([[inbox]]) and calls Stripe with an [[idem|idempotency key]]. Capture is the [[pivot|point of no return]]: before it a failure is undone, after it the saga only moves forward. Result: {sent} orders, {completed} completed, {cancelled} declined cards not charged, {twice} double charges, {refunds} refunds, {dlq} messages in the [[dlq|DLQ]].",
      },
      run_failed: {
        title: "The scoreboard: {failed} checks failed",
        problem: "This run did not pass every check on the scoreboard.",
        cause: "The scoreboard shows which ones failed.",
        solution: "A failing recording is not published as the example; it is kept to investigate.",
      },
    },
    glossary: {
      saga: { name: "saga", text: "A long transaction split into steps, each with its own undo. An orchestrator sends the next command when the previous one answers." },
      partition: { name: "partition", text: "A slice of a Kafka topic. A partition's messages are read in order, by one consumer of the group at a time. More partitions allow more consumers in parallel." },
      group: { name: "consumer group", text: "Consumers that share a topic's partitions: each partition has a single owner in the group." },
      lag: { name: "lag", text: "The queue: how many messages are in the partition and not yet handled by the group." },
      rebalance: { name: "rebalance", text: "When a consumer joins or leaves, the group reassigns the partitions. With cooperative-sticky, only the partitions that change owner stop." },
      az: { name: "availability zone", text: "A separate data center within a cloud region, with its own power and network. Here there are 3 logical zones, one broker in each." },
      replica: { name: "replica", text: "A copy of a partition on another broker. One is the leader and takes the writes; the others copy from it." },
      isr: { name: "ISR", text: "In-sync replicas: the replicas that are up to date with the leader. Only they can become leader without losing data." },
      acks: { name: "acks=all", text: "The producer counts a message as written only when every in-sync replica has it." },
      minisr: { name: "min.insync.replicas", text: "At 2, the broker refuses writes when fewer than 2 replicas are in sync. With acks=all, every confirmed message is on at least 2 brokers." },
      offset: { name: "offset commit", text: "The consumer marks how far it has handled the partition. What was read and not committed is delivered again to the next owner." },
      inbox: { name: "inbox", text: "A table with the id of each message already handled, written in the same transaction as its effect. A repeated message is recognized and dropped." },
      outbox: { name: "outbox", text: "The message to publish is written to the database in the same transaction as the state change; a relay publishes it to Kafka afterwards. There is never saved state without its message, or a message without its state." },
      idem: { name: "idempotency key", text: "An identifier sent with the call to Stripe. Repeating the call with the same key returns the same answer, without charging again." },
      pivot: { name: "point of no return", text: "The step after which the saga no longer undoes: here, capturing the payment. Failures after it are retried until they succeed." },
      session: { name: "session", text: "Each broker tells the controller every so often that it is alive. If that stops for longer than the session timeout (a few seconds), the controller counts it as down and moves leadership of its partitions to other replicas." },
      p99: { name: "p99", text: "99% of the orders took up to this long; only 1% took longer." },
      dlq: { name: "DLQ", text: "Dead letter queue: where messages go after failing every attempt, for someone to look at. Zero means none failed for good." },
    },
    help: {
      flow: "Orders created and sagas finished, per second. When arrivals stay above finishes, the queue grows.",
      charge: "How long an order waits until it is charged. p50: half the orders took up to this long; p99: nearly all.",
      lanes: "One lane per partition of the payment topic. The area is the partition's queue; the strip below takes the owner's color. No strip: no owner, during a rebalance.",
      groups: "Each saga service's queue. The one falling behind is the bottleneck.",
      steps: "How many sagas wait on each step right now. ◆ marks the point of no return.",
      azs: "One broker per zone. Each partition has a replica in each zone; below, the fewest in-sync replicas across all partitions.",
      score: "Checks at the end of the run, comparing our database with the Stripe, invoice and carrier simulators.",
    },
  },
};
for (const lang of ["pt", "en"]) Object.assign(TEXT[lang], STORY[lang]);

/** Text in `lang`, with {name} placeholders filled; dotted keys reach nested tables. */
export function tr(lang, key, vars = {}) {
  const pick = (table) => key.split(".").reduce((node, part) => node?.[part], table);
  const text = pick(TEXT[lang]) ?? pick(TEXT.en) ?? key;
  return String(text).replace(/\{(\w+)\}/g, (_, name) =>
    typeof vars[name] === "number"
      ? format(vars[name], Number.isInteger(vars[name]) ? 0 : 1, lang === "pt" ? "pt-BR" : "en")
      : String(vars[name] ?? ""));
}
