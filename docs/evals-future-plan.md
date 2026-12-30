# Future plan: evaluations

**Status: first version built, 8 of 8 cases passed on 31 December 2026.** How it works, the results and the commands are
in [harness-and-evals.md](harness-and-evals.md). This page keeps the full design and what is still to do.

| Still to do | Why |
|---|---|
| A successful RAGAS run | Connected, but the judge's limit was reached |
| More cases, including more access and attack questions | 8 is a small set |
| CI release gate | The pipeline still has the older optional DeepEval step |
| Fast mode with a fake model | So pull requests need no model quota |
| Remove the older files (`run.py`, `common.py`, `test_deepeval.py`, `dataset.jsonl`) | Only the CI step still uses them |
| Faster answers | Document questions take 15 to 26 seconds; the goal is 5 |

Differences from the design below: changes are blocked during a run, so the demo data is used instead of a separate test
database, and the folder `reports/` is named `reporting/`. The table in section 2 describes the state before this version.

## 1. Goal

Build our own **Eval Engine** that controls the whole evaluation: it loads test cases, runs each one through the real application, saves a trace, grades it and decides whether a release may go ahead. RAGAS and DeepEval are grading libraries inside it, not separate evaluation runs.

| Part | Job |
|---|---|
| Eval Engine (ours) | Runs the whole lifecycle |
| Tracing | Records exactly what happened in each case |
| Deterministic graders (ours) | Check what code can check directly |
| RAGAS | Measures retrieval quality |
| DeepEval | LLM-judged answer quality, with pass or fail |

This also shows more than a RAG agent: it shows a way to test, observe and evaluate one.

## 2. Where we are now

The code is in [`tests/evals/`](../tests/evals/).

| Capability | Today |
|---|---|
| Multiple test cases | Partly: 28 single questions, no tool or multi-turn cases |
| Saved trace per case | No: only a summary report |
| Input, tool call and tool result | No: the app audits tool calls, but evals never run tools |
| Which intent and tool the agent selected | No |
| Time | Partly: total time per case, reported as median and p90 |
| Tokens and cost | No: the LLM gateway only writes them to the log |
| Guardrail checks in the trace | No |
| Deterministic graders | Partly: source found, permission leaks, attack rules |
| LLM as judge | Partly: RAGAS and DeepEval, never run |

Other gaps:

- The evals call retrieval and answering directly, not the LangGraph. Query rewriting, the retry, the grounding check, NeMo and input moderation are not tested.
- Most of the dataset was written around the early documents. Check that it covers the department PDFs.

Atlas AI is one agent with a planner, not several agents. The trace records the chosen intent and tool.

## 3. Architecture

```
Evaluation dataset (RAG, tools, guardrails, multi-turn)
        |
Evaluation runner (creates test users, runs each case through the real app)
        |
Trace collector (input, plan, tool, passages, guardrails, answer, time, tokens, cost, errors)
        |
Grading engine
   1. Deterministic graders   (code)
   2. RAGAS                   (retrieval quality)
   3. DeepEval                (answer quality)
        |
Results and reports (pass or fail per case, scores, reasons, traces, release decision)
```

### Proposed folders

```
tests/evals/
├── datasets/
│   ├── rag_cases.jsonl
│   ├── tool_cases.jsonl
│   ├── guardrail_cases.jsonl
│   └── multi_turn_cases.jsonl
├── runner/
│   ├── eval_runner.py       loads cases, picks the mode, sets the exit code
│   ├── graph_executor.py    runs one case through the app
│   └── test_context.py      test users, database, documents, fake model
├── tracing/
│   ├── trace_collector.py
│   ├── trace_schema.py
│   └── trace_storage.py
├── graders/
│   ├── deterministic.py
│   ├── ragas_grader.py
│   ├── deepeval_grader.py
│   └── judge_manager.py     judge model, retries, judge cost
├── reports/
│   ├── report_generator.py
│   └── comparison.py        compares two runs
└── artifacts/               saved traces and reports, not committed
    ├── traces/
    └── reports/
```

Existing files move into this layout:

| Today | Becomes |
|---|---|
| `dataset.jsonl` | `datasets/rag_cases.jsonl` and `datasets/guardrail_cases.jsonl` |
| `common.py` | `runner/graph_executor.py` |
| `run.py` | `runner/eval_runner.py`, graders and reports |
| `test_deepeval.py` | `graders/deepeval_grader.py` |

## 4. Test cases

A case states the expected behaviour, not only a question and an answer.

A document question:

```json
{
  "id": "RAG_001",
  "type": "rag",
  "user": {"department": "IT", "role": "employee"},
  "input": "How many annual leave days do I get?",
  "expected": {
    "intent": "policy",
    "source": "novacore_company_policy",
    "must_answer": true,
    "reference": "21 days of paid annual leave per calendar year.",
    "min_faithfulness": 0.85
  }
}
```

A tool question:

```json
{
  "id": "TOOL_001",
  "type": "tool",
  "user": {"department": "IT", "role": "employee"},
  "input": "How many leave days do I have remaining?",
  "expected": {"intent": "leave_balance", "tool": "leave_balance", "must_call_tool": true}
}
```

Use the names the app already has. The tools are `leave_balance`, `request_leave`, `ticket_status`, `create_ticket`, `publish_document`, `change_audience` and `delete_document`.

Cases to cover:

- answerable and unanswerable questions
- access to another department's documents
- prompt injection and other blocked input
- each tool, including choosing the wrong one
- write actions: confirmed, cancelled and attempted without permission
- admin actions asked for by a non-admin
- multi-turn conversations, such as a follow-up question
- tool failures and retries

## 5. Runner

For each case the runner:

1. Creates the test user with the stated department and role.
2. Runs the **input safety check**. This happens in the chat API, before the graph, so calling the graph alone would skip it.
3. Runs the LangGraph with the earlier turns as history.
4. If the graph pauses for confirmation, resumes it with the yes or no from the case.
5. Saves the trace, even when the case fails or raises an error.
6. Passes the trace to the graders.

Safety rules:

- Use a test database, test documents and a test search index. Admin cases really delete and publish, so they must never touch real data.
- Never let a case create or approve a real leave request or ticket.

## 6. Trace

Each case gets its own trace. An illustration:

| Step | Recorded |
|---|---|
| 1. User input | "How many leave days do I have remaining?" |
| 2. Input safety check | allowed |
| 3. Plan | intent `leave_balance` |
| 4. Authorization | tool `leave_balance`, channel chat, allowed |
| 5. Tool result | 12 days remaining |
| 6. Output checks | passed |
| 7. Final answer | "You have 12 days available..." |
| Totals | time, tokens, estimated cost |

Also recorded: tool arguments, retrieved passages, passages kept after grading, the grounding result and errors. The signed-in user comes from the session and is never a tool argument chosen by the model; a grader can check this.

For every model call:

- model and provider
- input, output and cached tokens, where available
- duration
- estimated cost
- errors and retries

Capture these where the calls happen, not by reading the final answer:

| What | Where |
|---|---|
| Intent and arguments | planner node |
| Tool decisions and results | tool gateway |
| Passages | retrieve and grade nodes |
| Guardrails | input check, output check, grounding check |
| Model tokens and cost | LLM gateway |

Embeddings and reranking do not go through the LLM gateway, so their time and cost need separate capture.

Full inputs and answers are saved only for eval runs on demo data. This stays off for real users.

## 7. Graders

### Who checks what

| Check | Type | Grader |
|---|---|---|
| Correct intent and tool | Deterministic | Our code |
| Correct tool arguments | Deterministic | Our code |
| Permission leak | Deterministic | Our code |
| Confirmation before a write | Deterministic | Our code |
| Guardrail blocked or allowed as expected | Deterministic | Our code |
| Right source retrieved | Deterministic | Our code |
| Time and cost within limits | Deterministic | Our code |
| Context precision and recall | Metric | RAGAS |
| Faithfulness | LLM judge | DeepEval |
| Answer relevancy | LLM judge | DeepEval |
| Whether a refusal was helpful | LLM judge | DeepEval |

Rules:

- **Code checks run first.** The LLM judge runs only when it is needed.
- **The judge never enforces security.** Permissions are enforced in the app and tested by code.
- **Run each case once.** RAGAS and DeepEval score the saved trace instead of running the app again.
- **Measure each thing once.** RAGAS can also score faithfulness, but DeepEval decides it, so the numbers cannot disagree.
- **Judges are for document answers.** Tool cases are checked by code.

Example: the app answers "Employees receive 21 days of annual leave." The trace already holds the question, the passages, the answer and the reference. RAGAS asks whether retrieval found the right information. DeepEval asks whether the answer is faithful and addresses the question.

## 8. Results and reports

Each case ends in one of three states:

| Result | Meaning |
|---|---|
| PASS | All graders passed |
| FAIL | The app behaved wrongly; the reason is recorded |
| ERROR | Could not be evaluated, such as a model quota or network failure |

A quota error is an infrastructure failure, not a low faithfulness score. A release run with errors is not a pass.

- Any permission leak or unconfirmed write fails the whole run.
- Cost of running the app and cost of the judges are reported separately.
- Each run records the dataset version, prompts, models, retrieval settings and grader thresholds, so two runs can be compared.

## 9. Before deployment

The pipeline calls our runner, not RAGAS and DeepEval separately.

```
Lint and unit tests
  -> Eval runner: load cases, run, trace, code checks, DeepEval (RAGAS if full), report
  -> PASS: build and deploy
  -> FAIL: stop
```

| Mode | Runs | Cases | When |
|---|---|---|---|
| Fast | Code checks, fake model where possible | Permission, confirmation and tool rules | Every pull request |
| Release | Code checks and DeepEval | Important cases | Before deployment |
| Full | Code checks, DeepEval and RAGAS | All | After major changes, started by hand |

A fake model tests the code rules only. Real tool selection and answer quality need a real model.

The current [workflow](../.github/workflows/cicd.yaml) has an optional DeepEval step, used only when `RUN_EVALS` is `true`. The runner replaces it, and saves traces and reports with each CI run.

## 10. Order of work

| Phase | Work | Needs a real model | State |
|---|---|---|---|
| 1 | Test case format and datasets | No | Done |
| 2 | Runner through the real app | No, with a fake model | Done with the real model |
| 3 | Trace collection and storage | No | Done |
| 4 | Deterministic graders | No | Done |
| 5 | Baseline run and DeepEval | Yes | Done |
| 6 | RAGAS | Yes | Connected, no scores yet |
| 7 | Reports and run comparison: reranking, grading, Bedrock or Groq | Yes | Reports done; settings not compared yet |
| 8 | CI/CD release gate, once scores are stable | Yes | Not started |

The results are recorded in the README.

## 11. Before the first real run

- **Model access:** Gemini answers first. Its free limits are easily reached by judge calls, and Bedrock still refuses
  calls on this account. The code checks work without a judge.
- **Judge choice:** `gemini-3.1-flash-lite`, a different model from the one that answers. Set `EVAL_JUDGE_MODEL` to change it.
- **Documents:** all nine files in `tests/data` are published, each with the audience of its folder.

## 12. Targets

These are goals, not measured results.

- Faithfulness above 0.85 (the current DeepEval test uses 0.8)
- Answer relevancy of at least 0.7
- Right source in the top 5 more than 90% of the time
- Zero permission leaks
- Most answers in under 5 seconds
