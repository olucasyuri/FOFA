-- FOFA assistant core schema (sessions, messages, memories, pending_actions)
-- Private server-side storage accessed only by backend secret/service_role key.

create table if not exists public.sessions (
    id text primary key,
    title text not null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists public.messages (
    id text primary key,
    session_id text not null references public.sessions(id) on delete cascade,
    role text not null check (role in ('user', 'assistant', 'system')),
    content text not null,
    tool_events jsonb not null default '[]'::jsonb,
    created_at timestamptz not null default now()
);

create table if not exists public.memories (
    id text primary key,
    category text not null default 'general',
    content text not null,
    created_at timestamptz not null default now()
);

create table if not exists public.pending_actions (
    id text primary key,
    session_id text not null references public.sessions(id) on delete cascade,
    tool_name text not null,
    arguments jsonb not null default '{}'::jsonb,
    summary text not null,
    status text not null default 'pending' check (status in ('pending', 'approved', 'rejected', 'failed')),
    result jsonb,
    created_at timestamptz not null default now(),
    resolved_at timestamptz
);

-- Indexes for common query patterns and foreign keys
create index if not exists idx_sessions_updated_at
    on public.sessions (updated_at desc);

create index if not exists idx_messages_session_created
    on public.messages (session_id, created_at asc);

create index if not exists idx_memories_created_at
    on public.memories (created_at desc);

create index if not exists idx_pending_actions_status_session
    on public.pending_actions (status, session_id, created_at asc);

create index if not exists idx_pending_actions_session_id
    on public.pending_actions (session_id);

-- Security: enable RLS on all exposed tables and revoke direct client role access
alter table public.sessions enable row level security;
alter table public.messages enable row level security;
alter table public.memories enable row level security;
alter table public.pending_actions enable row level security;

revoke all on public.sessions, public.messages, public.memories, public.pending_actions from anon, authenticated;
