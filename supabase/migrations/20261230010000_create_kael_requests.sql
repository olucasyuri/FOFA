-- FOFA <-> Kael (MUSE) asynchronous request relay table
-- Private server-side table accessed only by backend secret/service_role key.

create table if not exists public.kael_requests (
    id text primary key,
    session_id text not null references public.sessions(id) on delete cascade,
    request_type text not null default 'consulta',
    content text not null,
    status text not null default 'pending'
        check (status in ('pending', 'processing', 'responded', 'failed')),
    response text,
    created_at timestamptz not null default now(),
    claimed_at timestamptz,
    responded_at timestamptz
);

create index if not exists idx_kael_requests_status_created
    on public.kael_requests (status, created_at asc);

create index if not exists idx_kael_requests_session_created
    on public.kael_requests (session_id, created_at desc);

alter table public.kael_requests enable row level security;
revoke all on public.kael_requests from anon, authenticated;
