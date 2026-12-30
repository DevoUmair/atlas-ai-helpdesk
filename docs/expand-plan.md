# Atlas Expansion Plan

From a single-user RAG demo to a secure, measured AI helpdesk for HR, IT and Finance.

> Planning history, written before the work started. Much of it has since been built, so "Today" below means then. For how the application works today, see [architecture.md](architecture.md).

## 1. Goal

Employees ask policy questions and raise requests. Atlas answers only from documents they are allowed to see, takes approved actions, and every change is measured before release.

## 2. Where the project is today

| Area | Today | Where |
|---|---|---|
| Login | None. Everyone is the same admin user | `app/demo_context.py` |
| Document access | Every upload goes to one group, `workspace` | `app/main.py` |
| Chat history | Not tied to a user | `app/memory.py` |
| Retrieval | Vector search, top 5, permission filter already in place | `app/vector.py` |
| Chunking | Fixed 1200 characters, 180 overlap | `worker/ingest.py` |
| Agent flow | Straight LangGraph pipeline, no saved state | `app/graph.py` |
| Guardrails | Regex patterns | `app/guardrails.py` |
| Approvals | Keyword match. A decision is recorded, nothing runs | `app/main.py` |
| Processing | Runs inside the web request | `app/main.py` |
| Pipeline | Syntax check, build, deploy | `.github/workflows/cicd.yaml` |

## 3. Target design

```
Browser
  | HTTPS
FastAPI
  |-- Middleware: request ID, login check, rate limit, size limit, logging
  |-- Role checks on every endpoint
  |
LangGraph (state saved in PostgreSQL)
  input guard -> rewrite question -> route
     |-- policy question -> hybrid search (permission filter) -> rerank
     |                      -> check evidence -> answer -> verify citations
     |-- personal data   -> HR tool (MCP)
     |-- action          -> confirm or approve -> ticket tool (MCP)
     |-- unclear         -> ask again or hand over to a person
  -> output guard

Upload -> S3 -> queue -> worker -> review -> published -> Pinecone + PostgreSQL
```

## 4. Key decisions

| Topic | Choice | Reason |
|---|---|---|
| Login | Amazon Cognito | No password handling. PostgreSQL login with Argon2 is the alternative |
| Roles and departments | Cognito groups, checked in FastAPI | One source of identity |
| Reranker | Pinecone hosted reranker | You already use Pinecone |
| Keyword search | PostgreSQL full-text search, merged with vector results by Reciprocal Rank Fusion | Your index uses cosine, and Pinecone's single-index hybrid search needs dot product |
| Evaluation | RAGAS for experiments, DeepEval for the pipeline gate | Different jobs |
| Guardrails | NeMo Guardrails, with the regex kept as a first filter | Cheap checks first |
| Agent state | LangGraph PostgreSQL checkpointer | Resume and real human approval |
| Tools | MCP servers for tickets and HR data | External systems only |
| Queue | Amazon SQS | Already on AWS |

## 5. Roles

| Role | Ask | Upload | Publish documents | Metrics and users |
|---|---|---|---|---|
| Employee | Yes | No | No | No |
| Content owner | Yes | Own department | No | No |
| Reviewer | Yes | Own department | Own department, not their own uploads | No |
| Admin | Yes | Yes | Yes | Yes |

## 6. Phases

Finish one phase, including its "Done when" checks, before starting the next.

### Phase 1: Secure

**Build**
- Cognito user pool and token verification, replacing the fixed user.
- HTTPS. Cognito requires it for sign-in redirects anywhere other than localhost.
- Role check on every endpoint, including `/api/admin/metrics`, which has none today.
- Audience choice at upload: all staff, HR, IT, Finance, managers.
- Owner on every conversation. Only the owner can read or continue it.
- Re-check permissions in PostgreSQL after Pinecone returns results.
- Review the owner rule: today an uploader can always read their own document, even after changing department.
- Start automated tests with `pytest`.

**Done when**
- A request without a valid token is rejected.
- An employee never receives an HR-only chunk, in answers, sources or history.
- One user cannot open another user's conversation.

### Phase 2: Measure

**Build**
- Test documents. `test_data/novacore_company_policy.pdf` covers all staff. Add fictional HR-only, IT-only and Finance-only documents so permissions can be tested.
- A test set of 50 to 100 questions with expected answer, source section and allowed role. Include unanswerable, forbidden, follow-up and attack questions.
- RAGAS run: context precision, context recall, faithfulness, answer relevancy.
- Record speed and cost per question.

**Done when**
- One command produces a score report.
- The baseline scores are saved in the repository.

### Phase 3: Better retrieval

Change one thing at a time and compare with the baseline.

1. Chunk by heading and section, and keep tables. The current Word parser skips tables.
2. Add a chunks table in PostgreSQL and keyword search.
3. Fetch 25 candidates, rerank, keep 5.
4. Rewrite follow-up questions into standalone questions.
5. Tune the relevance threshold.

The permission filter must apply to vector search **and** keyword search.

**Done when**
- A before-and-after table exists for each change.
- Changes that do not improve scores are removed.

### Phase 4: Reliability and harness

**Build**
- Middleware: request ID, rate limit, request size limit, safe error messages.
- Timeouts, retries with growing delays, a fallback model, a token budget per user.
- Idempotency keys for chat, upload and every action.
- Move processing to SQS and a worker. Retry failures and recover documents stuck in `processing`.
- Fix the case where a second processing call reports `ready` too early.
- Enforce the upload size limit at S3, not only after upload.
- PostgreSQL checkpointer, with a thread owner check and old checkpoint cleanup.
- Connection pooling for PostgreSQL.

**Done when**
- Sending the same request twice creates one result.
- Stopping the worker mid-job loses no document.

### Phase 5: Guardrails and document lifecycle

**Build**
- NeMo Guardrails on input, retrieved text and output: prompt injection, off-topic, personal data.
- Lifecycle: uploaded, scanned, waiting for review, published, retired.
- Virus scan on upload.
- Versions and deletion, removing old chunks from Pinecone and PostgreSQL.
- Permission changes update the search data.

**Done when**
- Only published documents appear in answers.
- The attack questions are blocked, and the rate of wrongly blocked normal questions is measured.

### Phase 6: Tools, MCP and human approval

**Build**
- Router: policy question, personal data, action, unclear.
- Ticket MCP server: create ticket, check status (GitHub Issues).
- HR MCP server with fake data: my leave balance, request leave.
- Real approval: the graph pauses, a reviewer decides, the graph continues. This replaces the keyword match.
- Audit log of every tool call.

**Rules**
- User identity comes from the token, never from the model.
- Re-read permissions when a paused run resumes.
- Nobody approves their own request.
- A resumed LangGraph node starts again from its beginning, so keep actions after the pause and give each an idempotency key.
- Treat tool results as untrusted text.

**Done when**
- Restart the app while a request waits for approval, approve it, and exactly one action happens.

### Phase 7: Production pipeline

**Build**
- Pipeline runs tests and DeepEval before building the image. Deployment stops if either fails.
- Temporary AWS roles instead of stored access keys.
- Staging environment, health-check based deployment, rollback.
- Database backups, dashboards and alerts for errors, speed and cost.
- Use one Python version: the Dockerfile uses 3.12 and the pipeline 3.11.

**Done when**
- A deliberately bad change is blocked by the pipeline.
- A rollback has been tried once.

## 7. Targets

Starting goals. Adjust them after the baseline.

| Measure | Target |
|---|---|
| Faithfulness | Above 0.85 |
| Right source in top 5 | Over 90% of questions |
| Permission leaks | Zero |
| Response time | Most answers under 5 seconds |

## 8. Risks

| Risk | What to do |
|---|---|
| Too much at once | Ship phase by phase. Phases 1 to 3 already make a strong project |
| Cost of models, reranking and evaluation | Set an AWS budget alert. Run the full evaluation only when retrieval or prompts change |
| NeMo adds delay and model calls | Measure it, and keep only the checks that help |
| Checkpoints and logs hold company text | Limit retention and access |
| Model-graded scores vary between runs | Compare over the whole test set and spot-check by hand |

## 9. Left out on purpose

Kubernetes, fine-tuning, multiple agents, and Gmail or Calendar connections. Add them only when a real need appears. Redis and Terraform are optional extras.

## 10. For the CV

Use each line only after it is built, with your real numbers.

- Built permission-aware RAG with role-based access control on Amazon Bedrock, Pinecone and LangGraph.
- Improved faithfulness from X to Y with structured chunking, hybrid search and reranking, measured with RAGAS.
- Added MCP tools with human approval, checkpointing and idempotent actions.
- Set up CI/CD on AWS with DeepEval quality gates.

Also prepare a short demo video, an architecture diagram, the score table and a README that explains why each tool was chosen.

## 11. Implementation status

Built on branch `feature/enterprise-rbac-agentic-rag`, tested, and evaluated with 8 cases. Results:
[harness-and-evals.md](harness-and-evals.md).

**Changed from the plan**

| Planned | Built | Reason |
|---|---|---|
| Amazon Cognito | Login stored in PostgreSQL | Uses the existing database, no new AWS setup |
| Amazon SQS | PostgreSQL job queue | No extra service |
| Two MCP servers | Direct functions, plus an MCP server for tickets | Own data needs no MCP |
| RAGAS and NeMo on Bedrock | NeMo uses the LLM gateway (Gemini first). The evaluations use DeepEval; RAGAS has no scores yet | This AWS account is refused by Bedrock |
| Graph pauses for the manager | Graph pauses for the user's confirmation; manager approval is a database step | Simpler and survives long waits |

**Not built**
- HTTPS, temporary AWS roles, staging environment, backups and alerts (AWS setup, not code)
- Virus scanning (for example GuardDuty Malware Protection for S3)
- Token-based cost budget (there is a daily question limit instead)
- The full test set of 50 to 100 questions (there are 8), RAGAS scores and before-and-after tables
- The new evaluation runner as a release gate in CI

## 12. Role change (later decision)

Sections 5 and 6 describe five roles. The application now has two: **admin** (documents, users, approvals,
guardrails, metrics) and **employee** (chat only). Accounts can be requested through sign-up and need admin
approval. NeMo Guardrails 0.24.1 follows the self-check pattern of the reference project, using the LLM gateway.
