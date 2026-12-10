-- Night Watch PostgreSQL foundation
-- Apply with Supabase SQL Editor or Supabase CLI migrations.
-- All state is scoped by session_id; account IDs are not globally unique.

create table if not exists public.night_sessions (
    session_id text primary key,
    gap_timeout_ms integer not null check (gap_timeout_ms >= 0),
    hold_capacity_per_hour integer not null check (hold_capacity_per_hour >= 0),
    night_start timestamptz not null,
    night_end timestamptz not null check (night_end >= night_start),
    next_seq bigint not null default 1 check (next_seq >= 1),
    last_processed_ts timestamptz,
    ended_at_seq bigint,
    start_payload jsonb not null,
    active_ruleset jsonb not null,
    created_at timestamptz not null default now()
);

create table if not exists public.accounts (
    session_id text not null references public.night_sessions(session_id) on delete cascade,
    account_id text not null,
    customer_id text not null,
    available_balance bigint not null,
    frozen boolean not null default false,
    primary key (session_id, account_id),
    unique (session_id, customer_id)
);

-- One row per consumed sequence, including 422 compilation failures.
-- payload is retained for exact duplicate-vs-mismatch checks.
create table if not exists public.processed_events (
    session_id text not null references public.night_sessions(session_id) on delete cascade,
    seq bigint not null check (seq >= 1),
    event_type text not null,
    event_ts timestamptz not null,
    received_at timestamptz not null,
    payload jsonb not null,
    http_status smallint not null check (http_status between 100 and 599),
    response jsonb not null,
    decision text,
    created_at timestamptz not null default now(),
    primary key (session_id, seq),
    check (received_at >= event_ts)
);
create index if not exists processed_events_type_ts_idx
    on public.processed_events (session_id, event_type, event_ts);

-- A timed-out missing sequence is remembered so later arrivals return STALE_SEQ.
create table if not exists public.skipped_sequences (
    session_id text not null references public.night_sessions(session_id) on delete cascade,
    seq bigint not null check (seq >= 1),
    skipped_at timestamptz not null default now(),
    primary key (session_id, seq)
);

create table if not exists public.holds (
    session_id text not null,
    ref_seq bigint not null,
    account_id text not null,
    amount bigint not null check (amount > 0),
    is_internal boolean not null default false,
    counterparty_account_id text,
    status text not null default 'OPEN' check (status in ('OPEN', 'FRAUD', 'LEGIT')),
    created_at timestamptz not null default now(),
    resolved_at timestamptz,
    primary key (session_id, ref_seq),
    foreign key (session_id, ref_seq)
        references public.processed_events(session_id, seq) on delete cascade,
    foreign key (session_id, account_id)
        references public.accounts(session_id, account_id),
    -- External counterparties are not configured bank accounts, so this
    -- identifier intentionally has no FK. Internal-account existence is
    -- validated by the API before the event reaches the pipeline.
    check (not is_internal or counterparty_account_id is not null)
);

-- Capacity is consumed only by final HOLD decisions and is never restored.
create table if not exists public.hold_hour_counts (
    session_id text not null references public.night_sessions(session_id) on delete cascade,
    dhaka_hour_start timestamptz not null,
    hold_count integer not null default 0 check (hold_count >= 0),
    primary key (session_id, dhaka_hour_start)
);

create table if not exists public.confirmed_fraud_payees (
    session_id text not null references public.night_sessions(session_id) on delete cascade,
    payee_account_id text not null,
    first_confirmed_at timestamptz not null default now(),
    primary key (session_id, payee_account_id)
);

-- Supabase is used as a backend database, not as a browser-facing data API.
-- Keep tables inaccessible to anon/authenticated clients. Backend DB connection
-- uses its own server-side credentials and must never expose them to clients.
revoke all on table public.night_sessions, public.accounts,
    public.processed_events, public.skipped_sequences, public.holds,
    public.hold_hour_counts, public.confirmed_fraud_payees
    from anon, authenticated;
