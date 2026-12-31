# Architecture, tools and functions

![Architecture diagram](Atlas%20AI%20Architecture%20Diagram.png)

Vector version: [architecture.svg](architecture.svg). Full project document:
[Atlas_Enterprise_AI_Project_docs.pdf](Atlas_Enterprise_AI_Project_docs.pdf).

Blue lines in the diagram follow a question and amber lines follow a document. PostgreSQL has the final say on
permissions.

## LangGraph

![LangGraph flow](langgraph.svg)

## Question flow

```text
Browser
 -> middleware (request ID, size limit, CSRF header)
 -> session and department from the database
 -> rate limit
 -> greeting, thanks or goodbye -> Alex replies at once (no model call)
 -> daily limit
 -> guardrails: built-in rules, then NeMo input rail      (violation: warning, logged)
 -> LangGraph planner
      policy question -> retrieve -> grade -> generate -> verify
                         (verify: citations, secrets, NeMo output rail, grounding, personal data)
      read-only tool  -> lookup
      action          -> confirm (pauses) -> run once
      data command by an employee -> refused and logged
```

The page shows each LangGraph step as it starts, using `POST /api/chat/stream`. `POST /api/chat` gives the same answer
in one piece.

## Retrieval

1. Rewrite a follow-up into a standalone question.
2. Vector search (Pinecone, filtered by department) and keyword search (PostgreSQL).
3. Merge with Reciprocal Rank Fusion.
4. Re-check department and published status in PostgreSQL.
5. Rerank and keep the best 5. The reranker reads the document name with each section, because sections often do not
   name their own document. The name is also included when a section is embedded.
6. Drop injected instructions and mask personal data.
7. Grade relevance (one model call). If nothing is relevant, reword and search once more.

A keyword hit must share at least two meaningful words with the question (one if it only has one).

## Design choices

| Choice | Alternative | Reason |
|---|---|---|
| Login in PostgreSQL | Amazon Cognito | Uses the existing database, with no new AWS setup |
| PostgreSQL job queue | Amazon SQS | No extra service to run |
| PostgreSQL keyword search with rank fusion | Pinecone hybrid search | The index uses cosine; single-index hybrid search needs dot product |
| Direct functions for leave and tickets | MCP servers for both | The data is Atlas's own, so MCP is only for outside clients |
| Pause for the user; admin approval is a database step | Keep the graph paused for the admin | Simpler, and survives long waits |
| Built-in rules before NeMo | NeMo alone | Cheap checks run first |
| Own evaluation runner with DeepEval and RAGAS inside | Running each library alone | One run and one trace per case, and code decides security |

## LLM gateway

`rag/gateway.py` sends every chat call (answers, grading, grounding, rewriting and intent planning) through a
LiteLLM router. Providers are tried in this order: Google Gemini, OpenRouter, Groq, Amazon Bedrock. A provider
without a key is skipped, and the next one takes over when a call fails or returns nothing. It runs inside the app,
so there is no extra service. Each call logs the provider, model, tokens and estimated cost. NeMo Guardrails uses
the same gateway. Embeddings stay outside it: Bedrock, with a Pinecone-hosted backup.

## Guardrails

| Stage | Check | Function | If the check cannot run |
|---|---|---|---|
| Upload | Secrets, injected instructions | `worker/ingest.py`, NeMo document rail | Document not processed |
| Input | Rules, then NeMo | `moderation.check` | Question refused |
| Retrieval | Injected instructions, personal data | `rules.safe_passages`, `pii.mask` | Always runs |
| Retrieval | Relevance | `checks.relevant` | Top 3 passages kept |
| Output | Citations, secrets, NeMo, personal data | `verify` | Answer withheld |
| Output | Grounding | `checks.grounded` | Answer withheld |
| Database replies | Secrets, personal data | `lookup`, `confirm` | Always runs |
| Action | User confirmation | `confirm` | Nothing changes |

Personal data masking is pattern based (card numbers, ID, passport and account numbers, labelled personal phones,
personal email addresses). It does not find names or free-text details, and the stored chunks are not changed.

## Document flow

```text
upload (department required) -> S3 -> queued -> processing -> review -> published
new version: uploaded beside the old one; the old one is deleted on publish
delete: hidden first, then vectors, S3 object and records removed
```

The worker claims jobs from PostgreSQL, retries up to 3 times and recovers jobs left by a crash.

## Chat tools

| Tool | Function | Who | Confirmation |
|---|---|---|---|
| My leave balance | `hr.get_my_leave_balance` | Everyone, own data | No |
| Request leave | `hr.request_leave` | Everyone | User confirms, then admin approves |
| Create ticket | `tickets.create_ticket` | Everyone | User confirms |
| Ticket status | `tickets.check_ticket_status` | Everyone, own tickets | No |

## Admin chat commands

| Say | Function | Confirmation |
|---|---|---|
| "delete the salary bands document" | `library.delete` | Yes |
| "publish the handbook" | `library.publish` | Yes |
| "make the handbook visible to HR" | `library.change_audience` | Yes |

Commands are recognised by fixed rules (`router.admin_command`), not by the model. Employees are refused.
Uploading and user management are done on their pages.

The MCP server (`mcp_servers/ticket_server.py`) exposes `create_ticket` and `check_ticket_status` to other clients.

## Tool gateway

The chat agent and the MCP server run every tool through `agent/tool_gateway.py`, which checks
`agent/tool_policy.yaml`:

1. Permission: the tool and channel (chat or MCP) must be listed for the user's role, and department if named.
2. Confirmation: chat actions run only after the user confirms. Permission is checked before asking and again
   when running.
3. Rate limit: per user and tool, counted in each process, so chat and MCP count separately.
4. Audit: each decision is written to `audit_events` as `tool_call`, without arguments. Refusals also appear on the
   Guardrails page.

The tools keep their own role checks, and document search keeps its department filter. Pages such as Documents and
Users are API routes, not agent tools, and are protected by `require('admin')`.

Over MCP only ticket tools are allowed. The MCP client starts the server itself (stdio), and asking before a tool
runs is the client's job. For VS Code, put this in `.vscode/mcp.json`; it prompts for the token, so none is saved
in the file:

```json
{
  "inputs": [{"type": "promptString", "id": "atlasToken", "description": "atlas_session cookie", "password": true}],
  "servers": {
    "atlas-tickets": {
      "type": "stdio",
      "command": "${workspaceFolder}/.venv/Scripts/python.exe",
      "args": ["-m", "mcp_servers.ticket_server"],
      "cwd": "${workspaceFolder}",
      "env": {"ATLAS_SESSION_TOKEN": "${input:atlasToken}"}
    }
  }
}
```

## Main functions

| Module | Functions | Purpose |
|---|---|---|
| `security/auth.py` | `login`, `logout`, `principal`, `require` | Sessions and role checks |
| `security/passwords.py` | `hash_password`, `verify_password`, `generate_password` | Passwords |
| `services/library.py` | `find`, `publish`, `delete`, `change_audience` | Admin-only document actions |
| `services/memory.py` | `open_conversation`, `history`, `save_turn` | Private chat history |
| `rag/retrieval.py` | `retrieve`, `rerank`, `reciprocal_rank_fusion` | Permission-aware search |
| `rag/llm.py` | `answer`, `complete`, `rewrite_question`, `embed_query`, `embed_documents` | Model calls |
| `rag/gateway.py` | `chat`, `router` | LiteLLM router with fallback |
| `rag/checks.py` | `relevant`, `reword`, `grounded` | Relevance grading and grounding |
| `guardrails/pii.py` | `mask` | Hide personal data |
| `rag/vector.py` | `search`, `upsert`, `set_audience`, `delete_document` | Pinecone |
| `agent/graph.py` | `chat`, `resume`, `build_graph` | LangGraph flow |
| `agent/tool_gateway.py` | `check`, `run` | Authorization for agent tools |
| `agent/router.py` | `plan`, `admin_command` | Intent routing |
| `agent/smalltalk.py` | `kind`, `reply` | Instant replies to greetings, and the assistant's name |
| `guardrails/moderation.py` | `check`, `record`, `warning_text` | Warnings |
| `guardrails/nemo.py` | `allowed` | NeMo rails |
| `worker/chunking.py` | `parse`, `chunk_pages` | Split documents by heading |
| `tests/evals/runner/eval_runner.py` | `run_case`, `main` | Evaluation runner |

## API

Interactive documentation: `/api/docs`. State-changing requests need the header `X-Requested-With: atlas`.

| Route | Who |
|---|---|
| `POST /api/auth/signup`, `/login`, `/logout`; `GET /api/auth/me` | Anyone |
| `POST /api/chat`, `/api/chat/stream`, `/api/actions/{id}/decision`, `/api/feedback`; `GET /api/conversations/{id}/messages` | Signed in |
| `GET /api/documents`; `POST /uploads`, `/{id}/complete`, `/{id}/publish`, `/{id}/audience`; `DELETE /{id}` | Admin |
| `GET`, `POST /api/admin/users`; `PATCH`, `DELETE /api/admin/users/{id}` | Admin |
| `GET /api/admin/approvals`, `/guardrails`, `/metrics` | Admin |
| `POST /api/admin/leave/{id}/decision`, `/tickets/{id}/close` | Admin |
| `GET /health/live`, `/health/ready` | Anyone |

## Evaluations

How they work, with results: [harness-and-evals.md](harness-and-evals.md).

| Measure | Target | Run of 31 December 2026 (8 cases) |
|---|---|---|
| Faithfulness | Above 0.85 | 1.00 on the 3 judged answers |
| Permission leaks | None | None in the 1 access case |
| Right source | Over 90% of questions | 3 of 3 |
| Response time | Most answers under 5 seconds | Missed: 15 to 26 seconds for single document questions |

## Database tables

`users`, `sessions`, `documents`, `doc_chunks`, `conversations`, `chat_messages`, `pending_actions`,
`idempotency_keys`, `leave_balances`, `leave_requests`, `tickets`, `guardrail_events`, `audit_events`,
`feedback`. LangGraph creates its own checkpoint tables.

## Delivery pipeline

| Step | Runs on | What happens |
|---|---|---|
| 1. Branch and pull request | you | Work on a feature branch; never directly on `main` |
| 2. Checks | every pull request | Lint, unit and leak tests, dependency audit, optional DeepEval gate |
| 3. Review and merge | you | Merge only when checks pass |
| 4. Build | push to `main` | Docker image tagged with the commit, pushed to ECR |
| 5. Database upgrade | EC2 | `scripts/init_db.py`, additive only |
| 6. Deploy and verify | EC2 | New container, readiness check, rollback on failure |

Protect `main` in GitHub settings so it needs a pull request and passing checks.
