-- Phase 7C: transactional event repository support.
-- state_snapshot stores non-relational evaluator history and derived state;
-- balances, processed responses, holds, capacity counters and fraud payees
-- remain mirrored in their normalized tables within the same transaction.
alter table public.night_sessions
    add column if not exists state_snapshot jsonb not null default '{}'::jsonb;

-- A pending arrival is durable across API workers and lets the sequencer
-- distinguish a missing sequence from one currently waiting to be processed.
create table if not exists public.pending_arrivals (
    session_id text not null references public.night_sessions(session_id) on delete cascade,
    seq bigint not null check (seq >= 1),
    created_at timestamptz not null default now(),
    primary key (session_id, seq)
);
create index if not exists pending_arrivals_order_idx
    on public.pending_arrivals(session_id, seq, created_at);

revoke all on table public.pending_arrivals from anon, authenticated;
