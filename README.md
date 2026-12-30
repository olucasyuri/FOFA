# FOFA — Assistente Pessoal Híbrida (v0.2 · Supabase)

Assistente pessoal estilo JARVIS chamada **FOFA**, com **voz feminina (`pt-BR`)**, construída em **Python 3.13 + FastAPI + PWA** para rodar em **modo híbrido**:
- **Localmente no Windows** (via `run_local.ps1` + agente opcional `companion/pc_agent.py`)
- **Na nuvem via Vercel** (Python Fluid Compute) com **Supabase (`FOFA`)** como banco persistente sincronizado entre **PC e celular**.

---

## O que já está pronto

- **Identidade & Voz Feminina (`pt-BR`)**
  - Persona feminina natural em português do Brasil.
  - Seleção automática de **voz feminina `pt-BR`** (prioriza vozes neurais/naturais como Francisca, Thalita, Maria, Luciana, Google Português do Brasil e penaliza vozes masculinas).
  - Seletor de voz e botão **"Testar voz"** na barra lateral para escolher a voz que você preferir em cada dispositivo.
  - Orbe animado com estados: *ociosa*, *ouvindo*, *pensando* e *falando*.
- **Persistência em nuvem via Supabase (`FOFA`)**
  - Projeto Supabase conectado: `tkggfnvmtxcqpjxidcwm` (`https://tkggfnvmtxcqpjxidcwm.supabase.co`).
  - Tabelas criadas com **RLS ativo** e acesso direto bloqueado para `anon`/`authenticated`:
    `sessions`, `messages`, `memories`, `pending_actions`.
  - Migração versionada em `supabase/migrations/20261230000000_create_fofa_core_tables.sql`.
  - Fallback automático para SQLite (`data/fofa.db`) quando `SUPABASE_SECRET_KEY` não estiver definido.
- **16 ferramentas modulares**
  - **GitHub**: listar repositórios, issues/PRs, commits/Actions e criar issues *(com aprovação)*.
  - **Vercel**: listar projetos, deployments, logs de build e redeploy *(com aprovação)*.
  - **E-mail (IMAP/SMTP)**: listar recentes/não lidos, buscar, ler corpo completo e enviar e-mail *(com aprovação)*.
  - **Memória persistente**: salvar e pesquisar fatos/preferências.
  - **MUSE (WhatsApp — ponte Fase 2)**: checar status, enviar mensagem *(com aprovação)* e webhook de entrada em `POST /api/integrations/muse/webhook`.
- **Segurança Human-in-the-loop**
  - Consultas executam automaticamente; ações externas exibem um **cartão de aprovação** antes de executar.

---

## 1. Como rodar localmente (Windows)

```powershell
# 1. Instalar dependências (caso ainda não tenha)
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 2. Criar seu .env
Copy-Item .env.example .env

# 3. No .env, cole a Secret key do projeto Supabase "FOFA":
#    Supabase Dashboard → Settings → API Keys → Secret key (sb_secret_...)
#    (e também GEMINI_API_KEY / GITHUB_TOKEN / VERCEL_TOKEN / EMAIL_*)

# 4. Iniciar a FOFA
.\run_local.ps1
```

Abra no PC: `http://127.0.0.1:8000`

> **Dica de segurança:** nunca coloque a `SUPABASE_SECRET_KEY` em arquivos `public/`, no frontend ou no Git. Use sempre `.env` localmente e Environment Variables na Vercel.

---

## 2. Variáveis principais (`.env` ou Vercel)

| Variável | Obrigatória? | Descrição |
| :--- | :---: | :--- |
| `FOFA_NAME` | Não | Nome exibido (padrão: `FOFA`). |
| `FOFA_ACCESS_KEY` | Recomendada na nuvem | Senha forte para proteger o painel publicado na Vercel. |
| `SUPABASE_URL` | Para nuvem | `https://tkggfnvmtxcqpjxidcwm.supabase.co` |
| `SUPABASE_SECRET_KEY` | Para nuvem | Chave secreta do Supabase (`sb_secret_...` ou `service_role` legada). |
| `LLM_PROVIDER` | Sim | `gemini` (padrão), `openai`, `openrouter` ou `ollama`. |
| `GEMINI_API_KEY` | Se usar Gemini | Chave do Google AI Studio. |
| `GITHUB_TOKEN` | Para GitHub | Personal Access Token (`repo` / `read:user`). |
| `VERCEL_TOKEN` | Para Vercel | Token em Vercel → Account Settings → Tokens. |
| `EMAIL_ADDRESS` / `EMAIL_PASSWORD` | Para E-mail | Use Senha de App (Gmail/Outlook com 2FA). |
| `MUSE_WEBHOOK_URL` / `MUSE_WEBHOOK_SECRET` | Fase 2 | Ponte bidirecional com seu agente **MUSE** do WhatsApp. |

---

## 3. Publicar na Vercel (PC + celular com HTTPS)

1. Envie `d:\FOFA` para um repositório privado no GitHub (o `.gitignore` já protege `.env`, `.venv/` e `data/`).
2. Importe o repositório na **Vercel**.
3. Cadastre em **Environment Variables**: `FOFA_ACCESS_KEY`, `SUPABASE_URL`, `SUPABASE_SECRET_KEY`, `LLM_PROVIDER`, `GEMINI_API_KEY`, `GITHUB_TOKEN`, `VERCEL_TOKEN` e `EMAIL_*`.
4. Abra a URL HTTPS gerada no celular e toque em **"Adicionar à tela inicial"** para instalar a **FOFA** como app (PWA).
   > Com HTTPS na Vercel, o microfone no celular funciona perfeitamente e o histórico/memórias ficam sincronizados no Supabase `FOFA`.

---

## 4. Servidor MCP para o MUSE (Kael)

A FOFA expõe um servidor **MCP Streamable HTTP (JSON-RPC 2.0, stateless)** em:

```text
POST https://fofa-ecru.vercel.app/mcp
Authorization: Bearer <FOFA_MCP_TOKEN>
```

- Protocolos suportados: `2025-11-25`, `2025-06-18`, `2025-03-26`, `2024-11-05`.
- Métodos: `initialize`, `notifications/initialized`, `ping`, `tools/list`, `tools/call`.
- **Segurança:** 13 ferramentas somente leitura, 4 internas (`fofa_memory_save`, `fofa_chat`, `fofa_kael_pending_requests`, `fofa_kael_submit_response`) e 3 de ação externa (`fofa_github_request_create_issue`, `fofa_vercel_request_redeploy`, `fofa_email_request_send`) que **nunca executam automaticamente** — apenas entram na fila de aprovação humana do painel web da FOFA.
- **Ponte assíncrona FOFA → Kael (`public.kael_requests`):**
  1. Você pede na FOFA (por voz, texto ou `/kael <pedido>`).
  2. A FOFA grava o pedido na tabela `kael_requests` (`pending`) e exibe um cartão ao vivo na tela.
  3. A rotina agendada do Kael chama `fofa_kael_pending_requests` (marca como `processing` para evitar duplicidade) e devolve o resultado via `fofa_kael_submit_response` (`responded` ou `failed`).
  4. A tela da FOFA detecta a resposta sozinha, exibe no chat e lê em voz feminina!

## 5. Agente Local (Windows)

```powershell
python companion/pc_agent.py --status
python companion/pc_agent.py --ping-fofa https://seu-projeto.vercel.app
```
