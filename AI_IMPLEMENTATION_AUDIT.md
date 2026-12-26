# MarketOS AI Implementation Audit

> **Historical record, superseded on 2026-12-26.** This audit describes an earlier state of the code. Many of its findings have since been fixed. [PROJECT_STATUS.md](PROJECT_STATUS.md) is the only current status document.

**Audit date:** 2026-12-24  
**Scope:** Existing repository implementation and tests. No application code was changed for this audit.

## Executive summary

MarketOS currently implements deterministic product analytics and a rule-based evidence aggregation endpoint. It does **not** make LLM calls, implement a LangGraph agent, embed documents, perform vector or hybrid retrieval, or evaluate model outputs. AI-provider and observability variable names in `.env.example` are future configuration placeholders, not evidence of working integrations. No external API key is required by the currently implemented product functionality.

The endpoint named `investigate` accepts a natural-language question, but does not parse or use the question to select metrics, cohorts, evidence sources, or hypotheses. It retrieves a fixed set of release, feedback-count, and funnel evidence for one product/date range, then returns fixed recommendations and caveats.

## Classification key

- **A — Fully implemented and tested:** Functionality exists and relevant repository tests exercise it.
- **B — Implemented but not tested:** Functionality exists, but no relevant test was found.
- **C — Partially implemented:** Some bounded functionality exists, but it does not meet the broader feature description.
- **D — Mocked or placeholder:** Configuration, scaffolding, fixed output, or mock-only behavior with no functional integration.
- **E — Not implemented:** No implementation found in source, dependencies, or test code.

## Findings by capability

| Capability | Class | Finding |
|---|---:|---|
| Gemini or other LLM provider configuration | **D** | `.env.example` lists `GEMINI_API_KEY`, but there is no corresponding settings field, SDK dependency, client, or call site. |
| Real model client and LLM calls | **E** | No provider client, prompt, completion/generation call, or model-response handling was found. |
| Secure LLM API-key loading | **E** | The Gemini key appears only as an empty template entry. It is not loaded by `app/config.py` or consumed by application code. |
| LangGraph state graph | **E** | No LangGraph dependency, `StateGraph`, nodes, edges, conditional transitions, or graph execution code was found. |
| Persisted agent state/checkpointing | **E** | No graph checkpoint, conversation state, or agent run persistence implementation was found. Ordinary relational application records are not agent checkpoint state. |
| Natural-language question interpretation | **C** | The question is accepted and echoed by `investigate`, but does not affect the selected metrics or evidence. |
| Metric/cohort selection from a question | **E** | No intent parser, metric planner, cohort selection, or question-to-query mapping exists. Analytics endpoints instead accept explicit structured request fields. |
| Evidence retrieval from application data | **C** | The investigation endpoint executes fixed workspace/product/date-filtered SQL queries for releases, feedback counts, and a checkout/payment funnel. It does not retrieve evidence based on the question. |
| Multiple hypotheses and investigation loop | **E** | No hypothesis generation, competing explanation evaluation, tool loop, or iterative investigation exists. |
| Evidence sufficiency assessment | **E** | The endpoint returns fixed limitations/recommendations; it does not calculate whether evidence is sufficient to support a conclusion. |
| Evidence-backed investigation response | **C** | The endpoint returns deterministic counts, release records, source labels, recommendations, and caveats. This is a fixed descriptive aggregation, not an AI-generated analysis or causal conclusion. |
| Feedback embeddings | **E** | No embedding model, embedding column/job, or embedding API is present. Feedback processing is deterministic keyword logic. |
| Vector retrieval | **E** | No vector store client, vector schema, similarity query, or Qdrant integration exists. |
| Hybrid retrieval | **E** | No combined lexical/vector retrieval pipeline exists. |
| Passing retrieved results into an LLM | **E** | Neither an LLM nor an LLM-bound retrieval pipeline exists. |
| Source references/citations | **C** | Release evidence contains the release ID; feedback and event aggregate evidence use `reference_id: null`. There is no citation validation or citation-to-source navigation. |
| LLM evaluation datasets/scoring | **E** | No LLM evaluation dataset, evaluator, benchmark, or output-quality scoring implementation was found. |
| Hallucination/unsupported-claim checks | **E** | No model output exists to validate; there is no claim-evidence entailment or citation coverage checker. |
| Agent/tool tracing | **E** | No tracing SDK or agent/tool execution instrumentation was found. A test name containing “traced evidence” only checks endpoint response fields; it does not demonstrate execution tracing. |
| Deterministic analytics | **A** | Funnel, cohort, anomaly, and experiment calculations are implemented in backend services and covered by focused tests. These are non-LLM analytics, not agentic AI. |
| Rule-based feedback processing | **A** | Sentiment, topics, issue category, feature mapping, summary truncation, and clusters use deterministic term matching and are exercised by feedback tests. They are not LLM/NLP model outputs. |

## LangGraph and agentic investigation details

### LangGraph

No graph implementation exists. The backend requirements in `services/api/requirements.txt` do not include `langgraph` or `langchain`; no imports or graph construction symbols were found. There are consequently no nodes, edges, conditional transitions, persistence/checkpoint configuration, or runnable investigation graph to enumerate.

### Current investigation path

- `services/api/app/api/routes/investigations.py` — `investigate` (`POST /api/v1/investigations/evidence`) checks product workspace access, applies a date window, counts feedback and negative feedback, retrieves up to ten releases, and optionally calculates a fixed checkout/payment funnel.
- `services/api/app/services/funnel_analytics.py` — `sequential_funnel_counts` performs deterministic funnel computation.
- `services/api/app/services/feedback_processing.py` — `process_feedback_text` and `aggregate_feedback_clusters` perform deterministic keyword processing and clustering.
- `apps/web/src/App.tsx` — `runInvestigation` sends the question and selected product to the evidence endpoint and renders the returned evidence, recommendations, and limitations.
- `services/api/tests/test_feedback_experiments.py` — `test_unified_investigation_returns_traced_evidence` verifies response contents and source types. It does not assert model use or produce traces.

The `question` parameter in `investigate` is only included in the response. The funnel is selected by fixed code (`app_opened → checkout_started → payment_completed`) when `feature_key` is `checkout`, `payment`, or absent. Recommendations are static strings. There is no multi-step agent execution.

## Retrieval, evidence, and citations

Current retrieval is ordinary relational SQL over the application database, scoped by workspace and product. It is not RAG:

- Release records are retrieved by date, ordered newest-first, limited to ten, and referenced by release ID.
- Feedback is summarized as total and negative counts; the aggregate evidence entry has no feedback record IDs.
- Event evidence is a funnel aggregate; the aggregate entry has no event IDs.
- No feedback document chunking, embedding generation, vector similarity, lexical search index, hybrid reranking, or LLM context assembly was found.

The source labels (`release`, `feedback`, `events`) identify broad data sources but do not function as precise citations for all findings.

## Evaluation and observability

Repository tests cover deterministic behavior and API contracts. For example:

- `services/api/tests/test_feedback_experiments.py` tests a known experiment calculation and checks evidence endpoint response fields.
- Analytics tests cover controlled funnel/cohort/anomaly outcomes.
- Feedback tests cover deterministic processing and duplicate handling.

These are not LLM evaluations. No labeled prompt/answer dataset, golden response set, judge/evaluator, hallucination check, agent decision log, or tool execution trace pipeline was found.

## External service and credential inventory

| Provider/service | Environment variable | Purpose indicated by repository | Implemented? | Local/mock fallback |
|---|---|---|---|---|
| Google Gemini | `GEMINI_API_KEY` (`.env.example`) | Planned LLM generation/summarization; template comment says AI services are for later phases. | **No.** Not loaded by settings, no Google SDK dependency, client, or call. | No LLM mock/fallback. Current summaries/processing are deterministic rules, not a model substitute. |
| Qdrant | `QDRANT_URL` (`.env.example`) | Planned vector retrieval endpoint. The variable is a URL, not an API key. | **No.** No Qdrant client/dependency, collection setup, embedding pipeline, or retrieval query. | None; no vector retrieval fallback exists. |
| Langfuse | `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` (`.env.example`) | Planned LLM/agent tracing and observability. | **No.** No Langfuse dependency, settings loading, or instrumentation. | None; application logs/tests are not Langfuse traces. |
| Other external AI/model services | None found | No other AI provider is configured in the inspected source or dependency manifests. | **No integration found.** | Not applicable. |

The application also uses PostgreSQL and Redis through `DATABASE_URL` and `REDIS_URL`, but these are application infrastructure, not AI-provider credentials. No external AI service key is necessary to run the currently implemented deterministic functionality.

## Source inventory inspected

- `services/api/requirements.txt` and `apps/web/package.json` — dependencies; no LLM, LangGraph, vector-store, or LLM tracing SDK.
- `.env.example` and `apps/web/.env.example` — environment template variables.
- `services/api/app/config.py` — actual backend settings loading.
- `services/api/app/api/routes/investigations.py` — investigation evidence route.
- `services/api/app/api/routes/analytics.py` and `services/api/app/services/{funnel_analytics,cohort_analytics,anomaly_detection,statistical_analysis}.py` — deterministic analysis.
- `services/api/app/api/routes/feedback.py` and `services/api/app/services/feedback_processing.py` — deterministic feedback pipeline.
- `services/api/tests/test_feedback_experiments.py` and analytics/feedback tests — existing verification.
- `apps/web/src/App.tsx` — UI invocation and rendering of investigation evidence.
- `README.md`, `PROJECT_STATUS.md`, `PROJECT_CONTEXT.md`, and `ARCHITECTURE.md` — documented implementation and planned AI phases.

## Overall assessment

The repository is **AI-integration-ready only at the configuration/documentation placeholder level**. It has useful deterministic analytics and cross-module data aggregation that could later serve an agent, but no executable LLM, LangGraph, RAG, evaluation, or agent-tracing integration is implemented. No claim of external AI functionality should be made until provider configuration is wired into settings, a client and explicit call path are added, and integration/evaluation tests are run with suitable credentials.
