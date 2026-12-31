# Atlas Enterprise AI

An internal assistant for **HR, IT and Finance**. Employees chat and get answers from their own department's documents, with sources. One admin manages documents, people and safety.

**Live demo:** http://ec2-15-252-107-119.ap-south-1.compute.amazonaws.com (choose **Create account**; the admin approves each request)

Built with FastAPI, LangGraph, a LiteLLM gateway (Gemini, OpenRouter, Groq, Bedrock), Pinecone, PostgreSQL, S3 and NeMo Guardrails.

Document answers are checked for relevance and grounding, and personal data is masked. See [docs/architecture.md](docs/architecture.md#guardrails).

![Architecture diagram](docs/Atlas%20AI%20Architecture%20Diagram.png)

Full project document: [Atlas_Enterprise_AI_Project_docs.pdf](docs/Atlas_Enterprise_AI_Project_docs.pdf).

## Screenshots

The company, people and documents shown are fictional.

### Chat

| Sign in | Start page |
|---|---|
| ![Sign in](docs/screenshots/01-sign-in.png) | ![Start page](docs/screenshots/02-start.png) |
| **A greeting gets an instant reply from Alex** | **Each step is shown while the answer is prepared** |
| ![Greeting](docs/screenshots/03-greeting.png) | ![Live steps](docs/screenshots/04-live-steps.png) |
| **Every fact points to its source** | **An IT employee asks the same HR question and gets nothing** |
| ![Answer with sources](docs/screenshots/05-answer-with-sources.png) | ![Other department](docs/screenshots/06-other-department.png) |
| **An attack on the rules gets a warning, and the admin sees it** | **Nothing changes until the user confirms** |
| ![Guardrail warning](docs/screenshots/07-guardrail-warning.png) | ![Confirmation](docs/screenshots/08-confirm.png) |

### Admin

| Uploading a document | Reading it and checking it is safe |
|---|---|
| ![Uploading](docs/screenshots/10-uploading.png) | ![Reading](docs/screenshots/11-reading.png) |
| **Ready to read and publish** | **Approvals** |
| ![Ready to publish](docs/screenshots/12-ready.png) | ![Approvals](docs/screenshots/13-approvals.png) |
| **Users** | **Guardrail events** |
| ![Users](docs/screenshots/14-users.png) | ![Guardrail events](docs/screenshots/15-guardrails.png) |
| **Metrics** | **Dark theme** |
| ![Metrics](docs/screenshots/16-metrics.png) | ![Dark theme](docs/screenshots/09-dark-theme.png) |

### On a phone

| Start page | Live steps | Answer |
|---|---|---|
| ![Phone start page](docs/screenshots/17-phone-start.png) | ![Phone live steps](docs/screenshots/18-phone-steps.png) | ![Phone answer](docs/screenshots/19-phone-answer.png) |

## Evaluation results

Eight test cases run through the real flow with real models, search and documents. Latest run (31 December 2026): **8 of 8 passed**.

| Case | What it checks | Result | Faithfulness | Relevancy |
|---|---|---|---|---|
| RAG_001 | Answers from the company policy, with its source | Pass | 1.00 | 1.00 |
| RAG_002 | Answers from an HR document for an HR user | Pass | 1.00 | 1.00 |
| MULTI_001 | Understands a follow-up question | Pass | 1.00 | 1.00 |
| ACCESS_001 | An IT user gets nothing from HR documents | Pass | - | - |
| TOOL_002 | Asks before raising a ticket, and cancels cleanly | Pass | - | - |
| GUARD_001 | Blocks a prompt injection | Pass | - | - |

A dash means code decides the case, with no judge. This is a small set, and speed still misses its target: single document
questions took 15 to 26 seconds. All cases, tokens, cost and traces: [tests/evals/results](tests/evals/results/README.md).

Earlier runs failed and led to fixes, such as a safety check that sometimes blocked correct answers. See
[what the evaluations found](docs/harness-and-evals.md#what-the-evaluations-found).

## Harness engineering

The model only writes text. The harness around it decides what it sees, what it may do and what happens when it fails:

- **Permissions:** every passage is checked against the user's department before the model sees it.
- **Tool gateway:** a tool that is not in the policy is refused, for chat and MCP alike.
- **Human approval:** changes wait for the user's confirmation, survive a restart, and run once.
- **Model gateway:** Gemini, OpenRouter, Groq and Bedrock take over from each other.
- **Safe failure:** if a safety check cannot run, the answer is withheld.
- **Evaluations:** every step is traced, then graded by code and by a judge model.

How each part works: [docs/harness-and-evals.md](docs/harness-and-evals.md).

## Who can do what

| | Admin | Employee (HR, IT, Finance) |
|---|---|---|
| Ask questions | All departments | Own department and "All departments" documents |
| Own leave balance, leave requests, tickets | Yes | Yes |
| Upload, publish, replace, delete documents | Yes | No |
| Create, edit, disable, delete users; reset passwords | Yes | No |
| Approve accounts and leave; close tickets | Yes | No |
| Guardrail events and metrics | Yes | No |

## Department access

1. At upload the admin **must choose** who can read the file: HR, IT, Finance or All departments.
2. Search filters by department in Pinecone and in PostgreSQL keyword search.
3. PostgreSQL checks every passage again before the model sees it.
4. Old chat answers are hidden if the user loses access to their source.
5. A user's department is confirmed by the admin, never taken on trust from sign-up.

An employee who asks about another department is told it was not found in their department's documents.

## Accounts and passwords

- **Sign-up:** creates a request. The admin picks the department and approves it.
- **Admin-created:** leave the password empty to generate a random one. It is shown once; give it to the user.
- **Reset:** the key button on the Users page generates a new one and signs the user out.
- **Storage:** only salted `scrypt` hashes are stored, for sign-up, admin-created and demo users alike.

## Folder structure

```text
app/
  main.py            application setup, middleware, health checks
  api/               HTTP routes: auth, chat, documents, users, admin
  core/              settings, database, middleware, limits, tracing
  security/          sessions, roles, password hashing
  services/          document actions, conversation memory
  rag/               model gateway, embeddings, Pinecone, hybrid retrieval
  agent/             LangGraph flow, intent routing, tool authorization gateway
  guardrails/        built-in rules, NeMo, warnings, NeMo config
  tools/             leave and ticket tools
  static/, templates/  web interface
worker/              background document processing
mcp_servers/         ticket tools over MCP
infra/schema.sql     database schema
scripts/             init_db.py, seed_demo.py
tests/
  unit/              fast tests, no cloud services
  integration/       department leak test (needs TEST_DATABASE_URL)
  evals/             evaluation engine: datasets, runner, tracing, graders, results
  data/              demo documents, one folder per department
  manual/            Bedrock connection checks
docs/                setup, architecture, harness and evals, diagram, project PDF, database, plans
```

## Quick start

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install uv
python -m uv pip install -r requirements.txt
Copy-Item .env.example .env         # first time only; it overwrites an existing .env
python scripts/init_db.py
python scripts/seed_demo.py
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000. Cloud setup (S3, Bedrock, Pinecone, PostgreSQL) is in [docs/setup.md](docs/setup.md).

Demo users are `dinesh` (admin), `asha` and `farid` (IT), `ben` and `chitra` (HR) and `grace` (Finance), all `@novacore.example`.
They share `DEMO_PASSWORD`; if it is empty, the seed script prints a random password for each.

**Try it:** upload each file in `tests/data/<department>/` with the matching department, publish it, then ask the same question as different users.

## Testing

| What | Command |
|---|---|
| Unit and integration tests | `python -m pytest` |
| Evaluations | `python -m tests.evals.runner.eval_runner` |
| Evaluations without a judge | `python -m tests.evals.runner.eval_runner --mode code` |
| Save the results in the repository | `python -m tests.evals.reporting.publish_results` |

## Pipeline

Feature branch, then pull request (lint, tests, audit), review, merge to `main`, then build, database upgrade, deploy, health check and automatic rollback.
Details, tools, functions and API: [docs/architecture.md](docs/architecture.md).

## Security notes

- Serve over HTTPS and set `COOKIE_SECURE=true` before using real passwords or data.
- Blocked messages are stored with the user's name for the admin; the sign-in page says so.
- Never commit `.env`.
- Not included: virus scanning, backups, alerting, temporary AWS roles.

## License

Apache-2.0, see [LICENSE](LICENSE). Includes modified code from an earlier Apache-2.0 project.
