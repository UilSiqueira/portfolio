// The landing page's content and logic: pure data and functions, no DOM, so `node --test`
// checks them (site/tests). The page (site.js) only draws what is here.

export const REPO = "https://github.com/UilSiqueira/portfolio";
const tree = (path) => `${REPO}/tree/main/${path}`;
const blob = (path) => `${REPO}/blob/main/${path}`;

export const TRACKS = ["ai", "systems"];

/** Where each project's links go. "chat" and "agent" links are filled at load time from
 * config.json, which the deploy writes (each runs on its own Lambda URL). */
export const PROJECTS = [
  {
    id: "chat", track: "ai", status: "live",
    links: [
      { key: "openChat", chat: "", primary: true },
      { key: "insideAnswer", chat: "demos/chat" },
      { key: "code", href: tree("projects/legal-chat") },
      { key: "decisions", href: blob("docs/adr/0007-legal-chat-embeddings-cohere.md") },
    ],
  },
  {
    id: "agent", track: "ai", status: "live",
    links: [
      { key: "openAgent", agent: "", primary: true },
      { key: "code", href: tree("projects/ops-agent") },
      { key: "decisions", href: blob("docs/adr/0005-operations-agent.md") },
    ],
  },
  {
    id: "kafka", track: "systems", status: "replay",
    links: [
      { key: "openReplay", demo: "/demos/kafka/", primary: true },
      { key: "code", href: tree("projects/payments-kafka") },
      { key: "decisions", href: blob("docs/adr/0008-payments-saga-orchestration.md") },
    ],
  },
  {
    id: "redis", track: "systems", status: "replay",
    links: [
      { key: "openReplay", demo: "/demos/redis/", primary: true },
      { key: "code", href: tree("projects/redis-cluster") },
      { key: "decisions", href: blob("docs/adr/0013-redis-cluster-production-elasticache.md") },
    ],
  },
];

export const PRACTICES = [
  { id: "decisions", href: tree("docs/adr") },
  { id: "cost", href: blob("docs/adr/0001-cost-strategy.md") },
  { id: "security", href: blob("docs/adr/0004-pipeline-iam-permissions-boundary.md") },
  { id: "failure", href: tree("projects/payments-kafka#chaos") },
  { id: "privacy", href: blob("docs/governance/data-protection-legal-chat.md") },
];

/** The track a path asks for: /ai and /systems open the page focused on one. */
export function trackFromPath(pathname) {
  const first = String(pathname || "/").split("/").filter(Boolean)[0];
  return TRACKS.includes(first) ? first : "all";
}

export function visible(projects, track) {
  return track === "all" ? projects : projects.filter((p) => p.track === track);
}

/** A link's address: a demo on this site (in the page's language), the chat or the agent
 * on its own URL (none until config.json says where), or an outside page as is. */
export function linkHref(link, lang, config = {}) {
  if (link.demo) return `${link.demo}?lang=${lang}`;
  for (const app of ["chat", "agent"]) {
    if (link[app] === undefined) continue;
    const url = config[`${app}_url`];
    if (typeof url !== "string" || !url.startsWith("https://")) return null;
    const base = url.endsWith("/") ? url : `${url}/`;
    return `${base}${link[app]}?lang=${lang}`;
  }
  return link.href;
}

/** The contact from config.json, only if it looks like an email address. */
export function contactAddress(config = {}) {
  const value = typeof config.contact === "string" ? config.contact.trim() : "";
  return /^[^\s@<>"']+@[^\s@<>"']+\.[a-z]{2,}$/i.test(value) ? value : null;
}

export const TEXT = {
  pt: {
    lang: "English",
    title: "Uild Siqueira · Portfólio",
    name: "Uild Siqueira",
    role: "Engenharia de software: sistemas distribuídos e IA aplicada",
    pitch: "Construo sistemas que continuam corretos quando algo quebra, e aplicações de IA em que o modelo propõe e o sistema decide. Cada projeto aqui roda de verdade, foi testado sob falha e tem as decisões escritas.",
    howToSee: "Os demos de Kafka e Redis são gravações de execuções reais, contadas passo a passo. O chat e o agente rodam ao vivo.",
    show: "Mostrar", all: "Tudo",
    tracks: {
      ai: { name: "IA aplicada", lead: "Modelos de linguagem com regras que o sistema impõe, avaliação medida e custo sob controle." },
      systems: { name: "Sistemas distribuídos", lead: "Mensageria, cache e consistência sob falha: zona fora do ar, nó morto, rebalanceamento." },
    },
    status: { live: "Ao vivo", replay: "Replay explicado", building: "Em construção" },
    links: {
      openChat: "Abrir o chat", openAgent: "Testar o agente", insideAnswer: "Por dentro de uma resposta", openReplay: "Ver o replay",
      code: "Código", decisions: "Decisões",
    },
    chatPending: "O endereço aparece quando a página está publicada.",
    projects: {
      chat: {
        title: "Chat sobre o Código de Defesa do Consumidor",
        summary: "Perguntas em linguagem comum; um modelo (gpt-oss-120b no Bedrock) escreve a resposta citando os artigos do CDC, e cada afirmação é conferida contra a lei antes de aparecer. Se algo não confere, o chat mostra só os artigos. Busca por significado (Cohere Embed v4), filtro de tema; aberto, com 10 respostas por dia para cada visitante.",
        facts: [
          "Recall@5 de 0,93 no conjunto de avaliação (99 perguntas)",
          "2,1% das respostas julgadas erradas (0,7% nas perguntas comuns); 10 modelos comparados",
          "Modelo de ameaças e revisão de LGPD escritos; custo parado US$ 0",
        ],
        note: "Quem julga as respostas é um júri de três modelos, ainda sem revisão de advogado.",
      },
      agent: {
        title: "Agente de operações",
        summary: "Um agente de atendimento que trata devoluções e contestações de cobrança numa loja fictícia. O modelo propõe a ação; o backend confere as regras e decide, e a página mostra cada decisão.",
        facts: [
          "117 execuções com o modelo real e nenhuma regra do backend violada",
          "4 modelos comparados no mesmo conjunto; o escolhido custa US$ 0,0008 por atendimento",
          "Casos prontos e truques (injeção, pedido de outra pessoa); 10 mensagens por dia por visitante",
        ],
        note: "",
      },
      kafka: {
        title: "Pagamentos com Kafka: Black Friday",
        summary: "Uma saga do pedido à entrega (estoque, pagamento, NF-e, etiqueta) sobre Kafka com 3 brokers em 3 zonas. No meio da rajada, uma zona cai, consumidores entram e um deles morre.",
        facts: [
          "Uma zona derrubada no meio do pico: 0 cobranças duplas, cada pedido conferido",
          "Outbox e inbox no Postgres, chave de idempotência na Stripe",
          "Testes de caos: provedor fora, mensagens repetidas, DLQ",
        ],
        note: "",
      },
      redis: {
        title: "Redis Cluster: tempestade de tráfego",
        summary: "6 nós em 3 zonas na frente de um Postgres lento. Com o tráfego no ar, 1.000 slots mudam de shard e um primário morre.",
        facts: [
          "0 escritas confirmadas perdidas (WAIT 1)",
          "Failover em ~8 s; o banco nunca passou de 4 leituras ao mesmo tempo",
          "Desenho de produção em ElastiCache, com o custo",
        ],
        note: "",
      },
    },
    practicesTitle: "Como eu trabalho",
    practices: {
      decisions: { title: "Decisões escritas", text: "{adrs} ADRs com as opções, os critérios e o porquê de cada escolha." },
      cost: { title: "Custo como requisito", text: "Infraestrutura em US$ 0–2 por mês: serverless, nada ligado 24 h, alertas de orçamento e corte automático do Bedrock." },
      security: { title: "Segurança desde o começo", text: "Deploy sem chaves (OIDC), permissões com limite, varredura de segredos em cada commit, modelo de ameaças do chat." },
      failure: { title: "Testado sob falha", text: "Testes de caos e de failover contam o que se perde; os placares conferem cada cobrança e cada escrita." },
      privacy: { title: "Dados pessoais", text: "Revisão de LGPD antes de guardar dados de alguém, com as perguntas para um advogado." },
    },
    replayTitle: "Por que replay",
    replayText: "Kafka e Redis precisam de máquinas ligadas. Para manter o custo perto de zero, mostro execuções reais gravadas, explicadas capítulo por capítulo: cada uma diz quando foi gravada e como rodar você mesmo. Ao vivo, rodo na entrevista.",
    contact: "Contato", showEmail: "Mostrar e-mail",
    source: "Código desta página",
    builtWith: "HTML, CSS e JavaScript, sem build; S3 + CloudFront.",
  },
  en: {
    lang: "Português",
    title: "Uild Siqueira · Portfolio",
    name: "Uild Siqueira",
    role: "Software engineering: distributed systems and applied AI",
    pitch: "I build systems that stay correct when something breaks, and AI applications where the model proposes and the system decides. Every project here really runs, was tested under failure and has its decisions written down.",
    howToSee: "The Kafka and Redis demos are recordings of real runs, told step by step. The chat and the agent run live.",
    show: "Show", all: "All",
    tracks: {
      ai: { name: "Applied AI", lead: "Language models with rules the system enforces, measured evaluation and cost under control." },
      systems: { name: "Distributed systems", lead: "Messaging, caching and consistency under failure: a zone down, a dead node, a rebalance." },
    },
    status: { live: "Live", replay: "Explained replay", building: "In progress" },
    links: {
      openChat: "Open the chat", openAgent: "Try the agent", insideAnswer: "Inside an answer", openReplay: "Watch the replay",
      code: "Code", decisions: "Decisions",
    },
    chatPending: "The address appears once the page is published.",
    projects: {
      chat: {
        title: "Chat about Brazil's Consumer Defense Code",
        summary: "Questions in plain language; a model (gpt-oss-120b on Bedrock) writes the answer citing the articles of the CDC, and each claim is checked against the law before it shows. If something does not check out, the chat shows the articles only. Search by meaning (Cohere Embed v4), a topic gate; open, with 10 answers a day per visitor.",
        facts: [
          "Recall@5 of 0.93 on the evaluation set (99 questions)",
          "2.1% of answers judged wrong (0.7% on ordinary questions); 10 models compared",
          "Threat model and data-protection review written; idle cost US$ 0",
        ],
        note: "The answers are judged by a jury of three models, not yet reviewed by a lawyer.",
      },
      agent: {
        title: "Operations agent",
        summary: "A support agent that handles returns and charge disputes in a fictional store. The model proposes the action; the backend checks the rules and decides, and the page shows every decision.",
        facts: [
          "117 runs with the real model and no backend rule broken",
          "4 models compared on the same set; the one chosen costs US$ 0.0008 per case",
          "Ready-made cases and tricks (injection, someone else's order); 10 messages a day per visitor",
        ],
        note: "",
      },
      kafka: {
        title: "Payments on Kafka: Black Friday",
        summary: "A saga from order to delivery (stock, payment, invoice, label) on Kafka with 3 brokers in 3 zones. Mid-burst, a zone goes down, consumers join and one of them dies.",
        facts: [
          "A zone taken down mid-peak: 0 double charges, every order checked",
          "Outbox and inbox on Postgres, idempotency key at Stripe",
          "Chaos tests: provider down, repeated messages, DLQ",
        ],
        note: "",
      },
      redis: {
        title: "Redis Cluster: traffic storm",
        summary: "6 nodes in 3 zones in front of a slow Postgres. Under traffic, 1,000 slots move between shards and a primary dies.",
        facts: [
          "0 confirmed writes lost (WAIT 1)",
          "Failover in ~8 s; the database never had more than 4 reads at once",
          "Production design on ElastiCache, with its cost",
        ],
        note: "",
      },
    },
    practicesTitle: "How I work",
    practices: {
      decisions: { title: "Decisions written down", text: "{adrs} ADRs with the options, the criteria and the why of each choice." },
      cost: { title: "Cost as a requirement", text: "Infrastructure at US$ 0–2 a month: serverless, nothing on 24/7, budget alerts and an automatic Bedrock cut-off." },
      security: { title: "Security from the start", text: "Keyless deploys (OIDC), bounded permissions, secret scanning on every commit, a threat model for the chat." },
      failure: { title: "Tested under failure", text: "Chaos and failover tests count what is lost; the scoreboards check every charge and every write." },
      privacy: { title: "Personal data", text: "A data-protection review (LGPD) before storing anyone's data, with the questions for a lawyer." },
    },
    replayTitle: "Why replays",
    replayText: "Kafka and Redis need machines running. To keep the cost near zero, I show recorded real runs, explained chapter by chapter: each says when it was recorded and how to run it yourself. Live, I run them in the interview.",
    contact: "Contact", showEmail: "Show email",
    source: "This page's code",
    builtWith: "HTML, CSS and JavaScript, no build step; S3 + CloudFront.",
  },
};

export const ADRS = 25; // checked against docs/adr by the tests

/** Text in `lang`, with {name} placeholders filled; dotted keys reach nested tables. */
export function tr(lang, key, vars = {}) {
  const pick = (table) => key.split(".").reduce((node, part) => node?.[part], table);
  const text = pick(TEXT[lang]) ?? pick(TEXT.en) ?? key;
  if (typeof text !== "string") return text;
  return text.replace(/\{(\w+)\}/g, (_, name) => String(vars[name] ?? ""));
}
