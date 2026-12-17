# ADR-0010: payments saga: the capture is the point of no return

- **Status:** accepted (2026-12-10; enforced in `saga.py`, tested in `tests/test_saga.py`
  and `tests/test_saga_table.py`)
- **Date:** 2026-12-10
- **Deciders:** portfolio author
- **Basis:**
  - Tradeoff Analysis Framework (`.ai-kit/knowledge/ai-system-design-guide/00-interview-prep/02-answer-frameworks.md`).
  - Step kinds (compensable, pivot, retriable): Chris Richardson, *Microservices
    Patterns* (Manning, 2018), chapter 4.
  - The NF-e cancellation rule: Ajuste SINIEF 07/05, clause 12, as amended by Ajuste
    SINIEF 44/20 (in force since 2020-12-11),
    https://www.confaz.fazenda.gov.br/legislacao/ajustes/2005/AJ_007_05 (read
    2026-12-10).
  - Stripe: refunds (https://docs.stripe.com/refunds), capture
    (https://docs.stripe.com/api/payment_intents/capture) and holds
    (https://docs.stripe.com/payments/place-a-hold-on-a-payment-method), read 2026-12-10.

## Context

The saga has six steps: reserve stock, authorize, capture, issue the NF-e, create the
label, notify. When a step fails for good, the saga can undo what came before
(compensate) or keep going until it succeeds. Undo is not free for every step:

- **Authorization (step 2)** is a hold. Stripe: "Você pode cancelar um pagamento antes de
  sua conclusão, sem custo" (you can cancel a payment before it completes, at no cost).
  Uncaptured PaymentIntents are cancelled by Stripe 7 days after creation by default.
- **Capture (step 3)** moves the money. Undoing it is a refund, and on a refund "As
  tarifas de processamento da Stripe referentes à transação original não são devolvidas"
  (Stripe's processing fees on the original transaction are not returned). The customer
  also sees a charge and a refund.
- **NF-e (step 4)**: "Em prazo não superior a vinte e quatro horas, contado do momento em
  que foi concedida a Autorização de Uso da NF-e, […] o emitente poderá solicitar o
  cancelamento da respectiva NF-e, desde que não tenha havido a circulação da
  mercadoria" (within 24 hours of the authorization, and only if the goods have not
  circulated). After that, undoing an invoice is not a cancellation.
- **Label and shipment (step 5)**: a parcel on its way comes back only through reverse
  logistics.

The common failures after the capture are not "this order is wrong" but "a provider is
down": SEFAZ unavailable, the carrier's API failing. They pass.

## Options

1. **The capture is the pivot.** Before it, a definitive failure compensates (cancel the
   authorization, release the stock). From it on, the saga never compensates: outages
   are retried (circuit breaker pauses the consumer), a definitive refusal (an invoice
   rejected for bad data, an address the carrier does not serve) stops the saga in
   `needs_attention` for an operator to fix and retry the step.
2. **Compensate everything**, refund included: any failure anywhere undoes the chain.
3. **Invoice and label before the capture**, so the capture is the last step.

## Criteria

| Criterion | Weight | Measured by |
|---|---|---|
| Customer harm | high | charges and refunds the customer sees for one order |
| Money lost | high | fees not returned, goods shipped and not paid |
| Legal and fiscal fit | high | NF-e rules: cancellation window, invoice before circulation |
| Operability | medium | what an operator must do, and how often |

## Analysis

| Criterion | 1. Capture is the pivot | 2. Compensate everything | 3. Capture last |
|---|---|---|---|
| Customer harm | a captured order waits for a provider to come back; no refund | an outage at SEFAZ refunds paid customers: charge, then refund | none from the order of steps, but see below |
| Money lost | none: holds are cancelled for free | Stripe's fees on every refunded order | an invoice and a label issued for an order whose capture then fails (an expired hold, a declined capture) |
| Fiscal fit | NF-e only after the money is in | NF-e cancelled within 24 h if possible; after that, not a cancellation | an NF-e issued before payment, to be cancelled within 24 h if the capture fails, and only if the goods have not left |
| Operability | outages need nothing (they drain); refusals need a fix and one retry | many reversals, some impossible (a parcel in transit) | cancellations of invoices and labels |

## Decision

Option 1: the capture is the pivot. Stock before payment (never charge for what is not
there); compensations only for the reservation and the hold, which cost nothing to undo;
after the capture the saga only moves forward.

Enforced in one place (`decide` in `saga.py`: `if saga.captured` → `needs_attention`,
never compensate), and the payment service refuses to cancel a captured payment
(`cannot cancel … it is succeeded`), a second guard. Tested:
- the pure state machine, every step (`tests/test_saga.py`);
- the saga table, one definitive failure at each of the six steps through the real
  services and simulators, Stripe asked at the end (`tests/test_saga_table.py`). With the
  pivot rule disabled, the three rows after the capture fail.

Revisit if: a business sells something whose fulfilment can fail for good after payment
(an item lost in the warehouse); then a refund becomes a forward step decided by a
person, not a compensation.

## Consequences

- Positive: no customer is refunded because a provider was down; Stripe's fees are only
  paid on orders that complete; the NF-e follows the payment.
- Negative: an order can sit in `needs_attention` holding a customer's money until an
  operator acts; that queue needs an owner and an alert (`SagasNeedAttention` in the
  Prometheus rules, `platform/observability/`). An authorization expiring before the capture (7 days by default)
  cancels the order: the saga table covers it.
- Follow-up: the README's paragraph "Why no refund after the capture" points here.
