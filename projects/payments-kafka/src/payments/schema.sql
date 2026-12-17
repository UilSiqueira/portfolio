-- Orchestrator and stock tables. One database for the demo; in production the stock
-- tables belong to the stock service's own database (each service owns its data).

create table if not exists orders (
    order_id        text primary key,
    idempotency_key text not null unique,   -- the client's Idempotency-Key header
    request_hash    text not null,          -- same key with another body: refused
    customer_ref    text not null,          -- a synthetic customer id; no personal data
    items           jsonb not null,
    amount_cents    bigint not null check (amount_cents > 0),
    currency        text not null,
    payment_method  text not null,          -- a test PaymentMethod id, e.g. pm_card_visa
    created_at      timestamptz not null default now()
);

create table if not exists sagas (
    order_id   text primary key references orders (order_id),
    state      jsonb not null,
    version    bigint not null,             -- optimistic check on every write
    updated_at timestamptz not null default now()
);

-- Transactional outbox: written in the same transaction as the state that caused it; a
-- relay publishes the rows to Kafka and marks them. message_id is unique, so a command is
-- recorded once even if the transaction that emits it is retried.
create table if not exists outbox (
    id           bigserial primary key,
    message_id   text not null unique,
    topic        text not null,
    key          text not null,             -- Kafka partition key: the order id
    payload      jsonb not null,
    created_at   timestamptz not null default now(),
    published_at timestamptz
);
create index if not exists outbox_unpublished on outbox (id) where published_at is null;

-- Inbox / idempotent consumer: a message is processed at most once per consumer.
create table if not exists processed_messages (
    consumer     text not null,
    message_id   text not null,
    processed_at timestamptz not null default now(),
    primary key (consumer, message_id)
);

-- Prices live here, not in the request: the backend computes the amount it will charge.
create table if not exists inventory (
    sku         text primary key,
    price_cents bigint not null check (price_cents > 0),
    available   integer not null check (available >= 0)
);

create table if not exists reservations (
    order_id text not null,
    sku      text not null,
    quantity integer not null check (quantity > 0),
    released boolean not null default false,
    primary key (order_id, sku)
);

-- Payment service: its record of each order's PaymentIntent, from Stripe's API responses.
create table if not exists payments (
    order_id     text primary key,
    intent_id    text not null unique,
    status       text not null,             -- the PaymentIntent status in the last response
    amount_cents bigint not null,
    updated_at   timestamptz not null default now()
);

-- Stripe's own view, from verified webhooks. Kept apart from `payments`, so the two can be
-- reconciled (an authorization that expired at Stripe, a capture we never saw answered).
-- A status only moves forward (rank), so a late or out-of-order webhook cannot undo it.
create table if not exists stripe_intents (
    intent_id     text primary key,
    order_id      text,
    status        text not null,
    status_rank   smallint not null,
    last_event_id text not null,
    updated_at    timestamptz not null default now()
);

-- Fulfillment service: the invoice and the label it obtained for each order.
create table if not exists fulfillments (
    order_id         text primary key,
    invoice_key      text,                  -- the NF-e access key (44 digits)
    invoice_protocol text,                  -- null while in contingency
    invoice_emission text,
    label_id         text,
    tracking_code    text,
    updated_at       timestamptz not null default now()
);

-- Notice service: one notice per order. It records the event only; no address is stored.
create table if not exists notices (
    order_id text primary key,
    channel  text not null,
    sent_at  timestamptz not null default now()
);
