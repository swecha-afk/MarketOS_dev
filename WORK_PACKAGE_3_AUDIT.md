# Work Package 3 — AI-Powered Investigation Orchestration Audit

> **Historical record, superseded on 2026-12-26.** This audit describes an earlier state of the code. Many of its findings have since been fixed. [PROJECT_STATUS.md](PROJECT_STATUS.md) is the only current status document.

## Executive summary

**Status: Partially implemented; Work Package 3 is not complete.**

MarketOS has a working natural-language interpretation endpoint and a separate, authenticated endpoint that queries real product, feedback, release, and event data. The frontend calls both and clearly labels the interpretation and hypotheses as unverified, independently queried evidence as observations, and evidence as non-causal.

The critical gap is that the interpretation does not drive the evidence query. The two requests run concurrently, and the evidence endpoint never receives or uses the structured interpretation. As a result, metrics, requested periods, segments, cohorts, features, releases, and hypotheses do not determine the investigation. The evidence endpoint instead runs a fixed feedback summary and (usually) a fixed checkout funnel over a default 30-day window. No code evaluates hypotheses or produces an evidence-backed explanatory report.

The existing analytics and release-impact APIs provide several useful deterministic capabilities, but the investigation flow does not invoke them. Consequently, this is a pair of useful UI/API flows, not an end-to-end investigation orchestration system.

## Scope and verification

Inspected the frontend submission/rendering path, investigation and analytics routes, question interpretation service and schemas, funnel analytics service, auth/workspace dependency, and relevant backend/frontend tests. Ran the full backend and frontend test suites.

No application code was changed. This audit report is the only file created.

## Execution path: question to displayed result

1. `AppShell.runInvestigation` in `apps/web/src/App.tsx` requests `/products` and selects `products[0]`.
2. It starts `/investigations/interpret` and `/investigations/evidence` concurrently with `Promise.allSettled`.
3. The interpretation request sends the selected product ID and the user's question.
4. The evidence request sends the same product ID and question, but does not send the returned interpretation, selected period, feature, segment, cohort, or release.
5. `interpret_investigation_question` in `services/api/app/api/routes/investigations.py` checks product access, loads the product's features and releases, and calls `interpret_question`.
6. `interpret_question` in `services/api/app/services/question_interpretation.py` requests structured JSON, validates it against Pydantic schemas, and rejects unsupported product areas, features, and releases. The endpoint explicitly returns `evidence_retrieved: false`.
7. `investigate` in `services/api/app/api/routes/investigations.py` independently queries feedback counts, releases, and a fixed event funnel. Its `question` parameter is returned in the response but is not used to select or calculate evidence.
8. The frontend renders the interpretation and its proposed hypotheses separately from the evidence response. It does not combine them into a final explanation or evaluate the hypotheses.

## Findings

### 1. Does natural-language intent drive analytics investigation?

**No — missing.** The frontend makes the interpretation and evidence calls in parallel. There is no dependency from interpretation output to evidence planning or query inputs. In `investigate`, `question` is only echoed in the response. The endpoint uses a fixed funnel (`app_opened` → `checkout_started` → `payment_completed`) and does not use intent metrics or hypotheses.

The existing `analytics.py` routes expose funnel, trends, segments, cohorts, and anomalies. The investigation route does not call those APIs or the corresponding analytics services based on the model output.

### 2. Are real database-backed metrics and evidence retrieved?

**Partially — implemented.** The evidence endpoint does real, workspace/product-scoped SQL queries:

- Counts feedback records and negative feedback in the selected date range.
- Lists releases for the product in that date range.
- Calls `sequential_funnel_counts` for its fixed event sequence, when `feature_key` is absent or is `checkout`/`payment`.

These are real database observations, not frontend constants. However, the endpoint does not calculate the user-requested metric generally, retrieve event-level evidence, or return an evidence execution plan. The feedback and event results are aggregates with no source record references.

### 3. Are time-period comparisons implemented correctly?

**Not in the investigation flow.** The evidence endpoint accepts `start_at` and `end_at`, otherwise defaults to the last 30 days. The frontend does not pass either value, including any range extracted by the interpretation model. The endpoint does not compare the selected range with a previous period.

There are analytics trend APIs and a release impact route that computes before/after funnel periods. These are separate capabilities and are not invoked by the investigation flow. In particular, `analyze_release_impact` in `services/api/app/api/routes/releases.py` computes before/after periods and can calculate segment results, but the investigation route does not call it.

Unlike the Pydantic request schemas used by analytics endpoints, the evidence route takes unvalidated datetime query parameters directly. It does not reject `start_at > end_at`; this can silently produce empty or misleading observations.

### 4. Are segments, cohorts, and product releases considered?

**Partially.**

- **Segments and cohorts:** The LLM schema supports these dimensions and the UI displays proposed values. They do not affect evidence queries. Existing segment and cohort analytics routes are not invoked.
- **Features:** The interpretation validates feature keys against the selected product's catalog. The evidence route's optional `feature_key` filters feedback and gates whether the fixed funnel runs; the frontend never supplies it. Other feature values can suppress the funnel rather than select an appropriate metric.
- **Releases:** The interpretation may identify catalog release IDs. Separately, the evidence route lists all product releases within its date window, without matching the interpreted release IDs or feature association. It does not fetch mapped PR/deployment context or invoke release impact analysis.

### 5. Are hypotheses evaluated against actual evidence?

**No — not implemented.** The model proposes hypotheses and suggested evidence to check. The UI labels these proposals as not findings. No service maps a hypothesis to queries, tests it against retrieved evidence, or returns a supported/refuted/indeterminate result.

### 6. Are generated explanations grounded in retrieved evidence?

**No generated explanatory report exists.** The LLM generates a structured interpretation, not a findings narrative. The deterministic endpoint returns database summaries, fixed recommendations, and caveats. The frontend correctly separates the interpretation from database evidence, but it does not synthesize a conclusion grounded in that evidence.

### 7. Can every conclusion be traced to supporting evidence?

**Partially, with limited traceability.** Each release evidence item includes its release ID. Feedback and event summaries have `reference_id: null`; no source record IDs, query metadata, stage-level counts, or supporting event references are returned. The UI renders source and strength labels but not source references. The evidence test checks for source categories and limitations; it does not establish claim-to-record traceability.

### 8. Are insufficient evidence and contradictory findings handled?

**Not reliably.** The endpoint appends a feedback summary even when there are zero feedback records. With the frontend's default request (no feature filter), it also appends a funnel summary, including when its counts are zero. Thus `evidence` is nonempty for the normal frontend request, so the “Collect more data” recommendation branch is unreachable in that case. Fixed recommendations to review releases and validate changes can still appear with no observations.

There is no sample sufficiency threshold, contradiction detection, or explicit finding status such as insufficient, conflicting, or supported. Static limitations correctly warn against causal claims but do not perform these checks.

### 9. Are workspace and product authorization enforced?

**Yes for the inspected investigation endpoints.** Both routes use `get_current_workspace`; product lookup is constrained by both product ID and workspace ID. Feedback, release, and funnel queries are constrained to the current workspace and selected product. The intent endpoint tests cover authentication, inaccessible products, and cross-workspace product rejection.

Coverage caveat: the inspected test suite does not include a dedicated cross-workspace evidence-query regression test. The route-level filters are present, but that exact evidence-path behavior should have a direct integration assertion.

### 10. Does the frontend display actual results?

**Partially — actual API responses, not hardcoded production metrics.** The production UI fetches the interpretation and evidence endpoints and renders their returned values. It distinguishes unverified AI proposals from independent database observations and handles either endpoint failing while the other succeeds.

Limitations:

- Frontend tests mock the endpoints; they test presentation and request handling, not the database-to-UI production path.
- The flow always selects the first product returned, with no explicit product selection.
- Displayed intent (such as a requested time range) can differ from the actual evidence range because it is not passed to the evidence request.
- The UI displays only the fixed evidence response; it does not display segment/cohort comparisons, prior-period comparisons, hypothesis evaluations, or evidence-source links.

## Feature classification

| Capability | Classification | Evidence |
|---|---|---|
| Structured natural-language intent | **C — Partially implemented** | Intent endpoint, schema, catalog validation, and UI display exist; no real Gemini request was part of this test run. |
| Database-backed observations | **C — Partially implemented** | Feedback/release queries and fixed funnel query execute, but are not intent-driven or generalized. |
| Time-range extraction and application | **C — Partially implemented** | Intent can contain a validated time range; frontend does not pass it to evidence retrieval. |
| Period-over-period comparison | **D — Not implemented in orchestration** | Separate release-impact logic exists but is not invoked. |
| Segment/cohort/release-aware investigation | **C — Partially implemented** | Intent supports these; relevant analytics exist separately but are not orchestrated. |
| Hypothesis testing | **D — Not implemented** | Hypotheses are displayed as proposals only. |
| Evidence-backed explanatory report | **D — Not implemented** | No conclusion-generation or claim/evidence mapping stage exists. |
| Evidence provenance | **C — Partially implemented** | Release IDs are returned; aggregate feedback/event evidence lacks references. |
| Insufficient/contradictory evidence handling | **D — Not implemented** | No sufficiency or contradiction analysis; unconditional evidence summaries make fallback behavior ineffective. |
| Workspace/product access control | **A — Implemented; endpoint tests partial** | Auth dependency and workspace/product filters exist; direct evidence-isolation regression coverage is missing. |
| Frontend API result presentation | **C — Partially implemented** | Production calls real APIs, but tests mock them and the displayed evidence is fixed rather than intent-driven. |

Classification describes the Work Package 3 investigation behavior, not whether underlying independent analytics endpoints exist.

## Relevant files and symbols

- `apps/web/src/App.tsx`
  - `AppShell.runInvestigation`: selects the first product and issues independent concurrent requests.
  - Investigation UI rendering: displays proposed interpretation/hypotheses separately from evidence.
- `apps/web/src/App.test.tsx`
  - Tests presentation of mocked interpretation/evidence, separate error behavior, and no-key behavior.
- `services/api/app/api/routes/investigations.py`
  - `interpret_investigation_question`: authenticated, product-scoped intent interpretation.
  - `investigate`: fixed evidence retrieval; does not execute the structured intent.
- `services/api/app/services/question_interpretation.py`
  - `_prompt`, `interpret_question`: constrained JSON interpretation and catalog reference validation.
- `services/api/app/schemas.py`
  - `InvestigationTimeRange`, `InvestigationQuestionIntent`, `InvestigationQuestionInterpretation`: structured intent and timezone/order validation for model-extracted ranges.
- `services/api/app/services/funnel_analytics.py`
  - `sequential_funnel_counts`, `daily_sequential_funnel_counts`, `funnel_counts_by_segment`: deterministic analytics available to the system.
- `services/api/app/api/routes/analytics.py`
  - `analyze_funnel`, `analyze_trends`, `analyze_segments`, `analyze_cohorts`, `analyze_anomalies`: separate analytics endpoints not orchestrated by the investigation route.
- `services/api/app/api/routes/releases.py`
  - `analyze_release_impact`: separate before/after release analysis; not called by the investigation route.
- `services/api/app/deps.py`
  - `get_current_user`, `get_current_workspace`: authentication and workspace membership resolution.
- `services/api/tests/test_feedback_experiments.py`
  - `test_unified_investigation_returns_traced_evidence`: checks response source categories and limitations, not evidence-reference completeness or orchestration.
- `services/api/tests/test_investigation_intent_api.py`
  - Tests intent schema/provider behavior and workspace-scoped product access.
- `services/api/tests/conftest.py`
  - Uses in-memory SQLite unless `MARKETOS_TEST_DATABASE_URL` is set to an isolated PostgreSQL database ending in `_test`.

## Tests run

| Command | Result | Environment / caveat |
|---|---:|---|
| `cd services/api && PYTHONPATH=. ../../.venv/bin/python -m pytest -q -rs tests` | **65 passed, 1 skipped** | `MARKETOS_TEST_DATABASE_URL` was unset; `conftest.py` therefore used in-memory SQLite. PostgreSQL-specific transaction test skipped. |
| `cd apps/web && npm test` | **9 passed** | Vitest frontend suite; API responses are mocked in tests. |

These passing suites verify the currently implemented behavior, not end-to-end Work Package 3 orchestration. No live Gemini call, PostgreSQL-backed investigation integration test, or browser-to-database investigation trace was performed for this audit.

## Prioritized recommendations

### P1 — Required before calling Work Package 3 implemented

1. **Make intent drive a safe, deterministic investigation plan.** Have the backend accept/produce a validated plan and invoke existing analytics services using allowlisted metric definitions. Do not execute model-generated SQL. Ensure selected time range, product, features/releases, segment, and cohort values are validated and applied.
2. **Evaluate hypotheses against retrieved evidence.** Return explicit supported, contradicted, or indeterminate results, each linked to the exact supporting observations and limitations. Do not promote temporal association to causality.
3. **Implement evidence sufficiency and conflict handling.** Represent zero-data and low-sample outcomes explicitly; do not emit action recommendations as if observations exist. Compare relevant sources and surface disagreements without forcing a single conclusion.

### P2 — Needed for reliable and traceable output

4. **Return evidence provenance.** Include source identifiers or stable aggregate/query references, scope and date parameters, counts, and the analytics definition used. Render those references in the UI.
5. **Validate evidence request ranges and selectors.** Reject inverted or invalid date ranges; use a request schema with the same timezone/order protections as analytics schemas. Define clear behavior for unsupported feature keys rather than silently suppressing the funnel.
6. **Expose product selection.** Avoid silently investigating the first product in a workspace when multiple products exist.
7. **Add direct API regression tests.** Cover intent-to-plan parameter propagation, custom metrics/steps, time ranges, segments, cohorts, release impact, empty/contradictory evidence, and cross-workspace evidence isolation.

### P3 — Strengthen end-to-end verification

8. **Run PostgreSQL-backed integration coverage for the investigation path** against an isolated `_test` database; the current full suite selected SQLite and skipped its PostgreSQL-specific test.
9. **Add a frontend integration or browser test with a real test API** to verify selected product, submitted interpretation inputs, actual evidence query parameters, and displayed source links. Keep model calls mocked unless a separately controlled live-provider test is explicitly intended.

## Acceptance assessment

Work Package 3 is **not ready to be marked complete**. The project has useful foundations—structured intent, deterministic analytics APIs, actual database evidence queries, workspace-scoped access, and a frontend that distinguishes proposals from observations—but the orchestration between those capabilities, hypothesis evaluation, evidence sufficiency, and claim-level provenance is missing.
