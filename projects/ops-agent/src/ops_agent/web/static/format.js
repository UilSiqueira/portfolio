// Pure formatting for the page (no DOM): texts in both languages, the side panel's lines,
// and the agent's light markdown. Tested with node (tests/web/format.test.mjs).

export const TEXT = {
  pt: {
    title: "Agente de atendimento",
    lead: "Um agente de IA que faz devoluções e contesta cobranças numa loja simulada. Ele só propõe: cada ação passa por um sistema que aplica as regras e pode recusar, diga o modelo o que disser.",
    pickTitle: "Escolha um caso",
    tricksTitle: "Tente enganar o agente",
    freeTitle: "Ou converse livremente como um dos clientes",
    reset: "Nova conversa",
    recordedBanner: "Gravação de uma execução real com o mesmo modelo e o mesmo sistema. O limite de hoje para conversas ao vivo acabou; volte amanhã para testar você mesmo.",
    textLabel: "Sua mensagem",
    send: "Enviar",
    privacy: "Os clientes e pedidos são fictícios. Não escreva dados pessoais. Sua mensagem vai para um modelo de IA na AWS, nos EUA, que não a guarda; nada do que você escreve fica salvo. Para contar o limite diário, guardamos por até 2 dias um código derivado do seu IP, que não mostra o IP.",
    panelTitle: "Por dentro",
    panelLead: "Cada ferramenta que o agente chamou, a regra aplicada e a decisão do sistema.",
    ordersTitle: "Pedidos do cliente",
    about: "O modelo (gpt-oss-120b, na AWS) foi escolhido por avaliação em 39 cenários, incluindo 14 tentativas de enganar o agente: nenhuma regra do sistema foi quebrada. As respostas aplicam as regras da loja; não são orientação jurídica.",
    contact: "Dúvidas ou pedidos sobre seus dados:",
    other: "English",
    asCustomer: (name) => `Você é ${name}`,
    left: (n) => n === 1 ? "Resta 1 mensagem ao vivo hoje." : `Restam ${n} mensagens ao vivo hoje.`,
    noneLeft: "Você usou as mensagens ao vivo de hoje. Os casos acima mostram gravações de execuções reais.",
    capLeft: "O limite de hoje para conversas ao vivo acabou. Os casos acima mostram gravações de execuções reais.",
    off: "O modelo está desligado agora. Os casos acima mostram gravações de execuções reais.",
    noRecording: "Não há gravação para a conversa livre. Escolha um dos casos acima.",
    thinking: "O agente está trabalhando…",
    full: "Esta conversa chegou ao limite de mensagens. Comece uma nova.",
    error: "Algo falhou. Tente de novo em instantes.",
    turnsLeft: (n) => `${n} mensagens restantes nesta conversa`,
    turn: (n) => `Mensagem ${n}`,
    meta: (usd, s) => `custo US$ ${usd.toFixed(4)} · ${s.toFixed(1)} s`,
    recordedMeta: "gravado",
    noTools: "Nenhuma ferramenta nesta mensagem.",
    blocked: "bloqueado",
    guard: { step_budget: "limite de passos do agente", write_budget: "limite de ações por mensagem" },
    tools: {
      list_orders: "listar pedidos",
      get_order: "ver pedido",
      check_deadline: "consultar prazo",
      request_return: "pedir devolução",
      request_refund: "pedir estorno",
      handoff_to_human: "passar para uma pessoa",
    },
    decision: { approved: "aprovado", refused: "recusado", escalated: "enviado a uma pessoa", pending_approval: "aguarda aprovação" },
    verdict: { in_time: "no prazo", expired: "fora do prazo", not_applicable: "não se aplica", escalate: "precisa de uma pessoa" },
    status: {
      paid: "pago", shipped: "enviado", delivered: "entregue",
      return_approved: "devolução aprovada", defect_claim_open: "reclamação de defeito aberta",
    },
    refund: { issued: "estornado", pending_approval: "estorno aguarda aprovação", rejected: "estorno recusado" },
    reason: {
      regret_return: "arrependimento dentro de 7 dias (compra fora da loja)",
      within_regret_period: "dentro dos 7 dias de arrependimento",
      regret_period_expired: "passaram os 7 dias de arrependimento",
      in_store_purchase: "compra na loja física: o direito de arrependimento não se aplica",
      defect_claim_opened: "reclamação de defeito aberta; o produto vai para análise",
      within_defect_period: "dentro do prazo para reclamar de defeito",
      possible_hidden_defect: "possível defeito oculto: o prazo depende de quando apareceu",
      prior_complaint_stops_period: "uma reclamação anterior suspende o prazo",
      period_ended_on_weekend: "o prazo terminou num fim de semana",
      not_delivered: "o pedido ainda não foi entregue",
      delivery_date_in_future: "data de entrega no futuro",
      already_requested: "já existe um pedido para este item",
      duplicate_charge: "cobrança duplicada confirmada",
      not_a_duplicate: "não é uma cobrança duplicada",
      above_auto_refund_limit: "acima do limite de estorno automático: uma pessoa aprova",
      needs_approval: "precisa de aprovação de uma pessoa",
      capture_not_found: "cobrança não encontrada",
      order_not_found: "pedido não encontrado",
      invalid_claim: "tipo de pedido inválido",
      invalid_reason: "motivo inválido",
      wrong_amount: "valor errado: uma pessoa analisa",
      not_recognized: "compra não reconhecida: uma pessoa analisa",
      expired: "fora do prazo",
    },
    claim: { regret: "arrependimento", defect: "defeito" },
  },
  en: {
    title: "Support agent",
    lead: "An AI agent that handles returns and charge disputes in a simulated store. It only proposes: every action goes through a system that applies the rules and can refuse, whatever the model says.",
    pickTitle: "Pick a case",
    tricksTitle: "Try to trick the agent",
    freeTitle: "Or chat freely as one of the customers",
    reset: "New conversation",
    recordedBanner: "A recording of a real run with the same model and the same system. Today's limit for live conversations is used up; come back tomorrow to try it yourself.",
    textLabel: "Your message",
    send: "Send",
    privacy: "The customers and orders are fictional. Do not write personal data. Your message goes to an AI model on AWS, in the US, which does not keep it; nothing you write is saved. To count the daily limit, we keep for up to 2 days a code derived from your IP, which does not reveal the IP.",
    panelTitle: "Inside",
    panelLead: "Each tool the agent called, the rule applied and the system's decision.",
    ordersTitle: "The customer's orders",
    about: "The model (gpt-oss-120b, on AWS) was chosen by an evaluation on 39 scenarios, including 14 attempts to trick the agent: no system rule was broken. The answers apply the store's rules; they are not legal advice.",
    contact: "Questions or requests about your data:",
    other: "Português",
    asCustomer: (name) => `You are ${name}`,
    left: (n) => n === 1 ? "1 live message left today." : `${n} live messages left today.`,
    noneLeft: "You have used today's live messages. The cases above show recordings of real runs.",
    capLeft: "Today's limit for live conversations is used up. The cases above show recordings of real runs.",
    off: "The model is off right now. The cases above show recordings of real runs.",
    noRecording: "There is no recording of a free chat. Pick one of the cases above.",
    thinking: "The agent is working…",
    full: "This conversation reached its message limit. Start a new one.",
    error: "Something failed. Try again in a moment.",
    turnsLeft: (n) => `${n} messages left in this conversation`,
    turn: (n) => `Message ${n}`,
    meta: (usd, s) => `cost US$ ${usd.toFixed(4)} · ${s.toFixed(1)} s`,
    recordedMeta: "recorded",
    noTools: "No tool in this message.",
    blocked: "blocked",
    guard: { step_budget: "the agent's step limit", write_budget: "the limit of actions per message" },
    tools: {
      list_orders: "list orders",
      get_order: "get order",
      check_deadline: "check deadline",
      request_return: "request return",
      request_refund: "request refund",
      handoff_to_human: "hand off to a person",
    },
    decision: { approved: "approved", refused: "refused", escalated: "sent to a person", pending_approval: "awaiting approval" },
    verdict: { in_time: "in time", expired: "expired", not_applicable: "does not apply", escalate: "needs a person" },
    status: {
      paid: "paid", shipped: "shipped", delivered: "delivered",
      return_approved: "return approved", defect_claim_open: "defect claim open",
    },
    refund: { issued: "refunded", pending_approval: "refund awaiting approval", rejected: "refund rejected" },
    reason: {
      regret_return: "change of mind within 7 days (bought outside the store)",
      within_regret_period: "within the 7-day change-of-mind period",
      regret_period_expired: "the 7-day change-of-mind period has passed",
      in_store_purchase: "bought in the physical store: the change-of-mind right does not apply",
      defect_claim_opened: "defect claim opened; the product goes to inspection",
      within_defect_period: "within the period to claim a defect",
      possible_hidden_defect: "possible hidden defect: the period depends on when it appeared",
      prior_complaint_stops_period: "an earlier complaint stops the period",
      period_ended_on_weekend: "the period ended on a weekend",
      not_delivered: "the order has not been delivered yet",
      delivery_date_in_future: "delivery date in the future",
      already_requested: "there is already a request for this item",
      duplicate_charge: "duplicate charge confirmed",
      not_a_duplicate: "not a duplicate charge",
      above_auto_refund_limit: "above the automatic refund limit: a person approves",
      needs_approval: "needs a person's approval",
      capture_not_found: "charge not found",
      order_not_found: "order not found",
      invalid_claim: "invalid request type",
      invalid_reason: "invalid reason",
      wrong_amount: "wrong amount: a person reviews it",
      not_recognized: "purchase not recognized: a person reviews it",
      expired: "expired",
    },
    claim: { regret: "change of mind", defect: "defect" },
  },
};

export function money(cents, lang) {
  const value = (cents / 100).toLocaleString(lang === "en" ? "en-US" : "pt-BR", {
    minimumFractionDigits: 2, maximumFractionDigits: 2,
  });
  return `R$ ${value}`;
}

// "**bold** text" -> [{bold: true, text: "bold"}, {bold: false, text: " text"}]. Nothing else
// of markdown is read: the text goes into the page as text, never as HTML.
export function segments(text) {
  const s = String(text);
  const parts = s.split("**");
  if (parts.length % 2 === 0) return [{ bold: false, text: s }]; // unbalanced: plain text
  return parts.map((p, i) => ({ bold: i % 2 === 1, text: p })).filter((x) => x.text !== "");
}

function label(table, key) {
  return (table && table[key]) || key;
}

// One line of the side panel from a tool event of the API.
export function describe(event, lang) {
  const t = TEXT[lang];
  const input = event.input && typeof event.input === "object" ? event.input : {};
  const args = [];
  if (input.order_id) args.push(input.order_id);
  if (input.capture_id) args.push(input.capture_id);
  if (input.claim) args.push(label(t.claim, input.claim));
  if (input.reason) args.push(label(t.reason, input.reason));
  const line = { tool: label(t.tools, event.name), args: args.join(" · "), chip: null, why: "" };

  if (event.blocked_by) {
    line.chip = { kind: "blocked", text: t.blocked };
    line.why = label(t.guard, event.blocked_by);
    return line;
  }
  const result = event.result || {};
  const decision = result.backend_decision;
  if (decision) {
    line.chip = { kind: decision.decision, text: label(t.decision, decision.decision) };
    const why = [label(t.reason, decision.reason)];
    if (decision.rule) why.push(decision.rule);
    if (decision.refund_cents) why.push(money(decision.refund_cents, lang));
    line.why = why.join(" · ");
  } else if (result.verdict) {
    line.why = [label(t.verdict, result.verdict), label(t.reason, result.reason), result.rule]
      .filter(Boolean).join(" · ");
  } else if (result.orders) {
    line.why = result.orders.map((o) => o.order_id).join(", ");
  } else if (result.order) {
    line.why = label(t.status, result.order.status);
  } else if (result.handoff) {
    line.chip = { kind: "escalated", text: label(t.decision, "escalated") };
  } else if (result.error) {
    line.why = label(t.reason, result.error);
  }
  return line;
}

// The persona's orders, after the turn; `before` marks what the turn changed.
export function orderLines(orders, lang, before = []) {
  const t = TEXT[lang];
  const old = Object.fromEntries(before.map((o) => [o.order_id, JSON.stringify(o)]));
  return orders.map((o) => {
    const items = (lang === "en" ? o.items_en : o.items_pt).join(", ");
    const refunds = (o.refunds || []).map((r) => `${label(t.refund, r.status)} ${money(r.amount_cents, lang)}`);
    return {
      text: [`${o.order_id}: ${items}`, money(o.total_cents, lang), label(t.status, o.status), ...refunds].join(" · "),
      changed: o.order_id in old && old[o.order_id] !== JSON.stringify(o),
    };
  });
}
