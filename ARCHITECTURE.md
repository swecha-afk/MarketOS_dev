# MarketOS architecture

## Current application boundaries

```text
apps/web
  React UI, cookie-auth API client, protected navigation, Product Intelligence

services/api
  app/api       HTTP routing
  app/models    SQLAlchemy persistence
  app/schemas   Pydantic request and response contracts
  app/security  password hashing and JWT handling
  app/services  ingestion, sample data, deterministic analytics, investigations, evaluation
  alembic       schema migration history
  scripts       data generation, evaluation, benchmarks
  tests         backend tests, run on SQLite and PostgreSQL

apps/browser-demo
  Packages the web app and the API into static files. The API runs in a browser
  worker through WebAssembly, with SQLite.
```

What works, what was measured and what is unverified is recorded in [PROJECT_STATUS.md](PROJECT_STATUS.md).

## Architectural decisions

- SQLAlchemy models own canonical relational state.
- Pydantic schemas define API contracts and validate external input.
- JWTs are carried in HttpOnly, SameSite cookies for the SPA; bearer auth remains supported for external clients.
- Auth sessions are registered by JTI and can be revoked on logout for both cookie and bearer use.
- Cookie-authenticated mutations require a signed double-submit CSRF token from `GET /auth/csrf`, echoed in `X-MarketOS-CSRF-Token`. The backend compares the cookie/header pair and verifies the HMAC signature. Bearer-authenticated mutations do not require this browser-specific token.
- A cookie-auth request opts out of returning the bearer token in the response body. The configured token lifetime controls cookie lifetime.
- The SPA restores identity from `/auth/me`; unauthorized API responses clear authenticated frontend state.
- PostgreSQL is the source of truth. Redis holds shared rate-limit counters when it is reachable.
- The frontend calls a versioned REST API under `/api/v1`.
- Product Intelligence passes the selected 7-, 14-, 30- or 90-day UTC date range and cohort definition to the analytics APIs; it renders conversion anomalies from the deterministic backend service.
- Alembic owns schema creation and migration; the API container upgrades before serving requests.
- Docker Compose provides local dependencies but remains optional for direct development.
- Redis is optional. Without it, rate limits are counted per API process. The health endpoint performs a bounded PING and reports unavailable status rather than failing startup.
- Neo4j is excluded until relationship complexity justifies it.

## Phase 2 event and analytics design

- `User` is a MarketOS account. Tracked product users are external `user_id` or `anonymous_id` values and are never conflated with account records.
- `Product` and `ProductEvent` are workspace-scoped. Event idempotency is enforced by unique `(workspace_id, event_id)`.
- `TrackedProductUser` stores external product identities separately from MarketOS accounts. Event ingestion upserts one per product/user ID; only an explicit `user_registered` event sets `registered_at`.
- Device, OS, platform, version, country, user type, acquisition channel, and timestamp are typed columns; sparse custom properties use JSON.
- Composite indexes support workspace/time, product/time, event/time, and user/time access patterns. Event reads are paginated.
- The generator emits ordered, repeatable journeys and inserts with bounded batches; its seeded event IDs make reruns idempotent. Controlled checkout-abandonment and payment-failure scenarios are labeled in event properties as synthetic ground truth.
- Identified ShopEase users receive a `user_registered` event before their first session; anonymous identities remain distinct and unregistered.
- Funnels use distinct identified users and require each step to occur after its predecessor within the requested date range.
- Segment assignment uses the dimension value at funnel entry.
- Cohorts are weekly and can use first product activity, explicit registration time, or first `payment_completed`; incomplete retention weeks are marked.
- Trend conversion counts sequential funnel completion on the same UTC calendar day as entry.
- Anomaly detection uses rolling population mean and standard deviation for event activity and same-UTC-day funnel conversion. Missing conversion days without entrants are excluded from baselines; zero-variance deviations are flagged without emitting an infinite z-score. Anomaly records explicitly do not claim causation.

## Phase 3 release intelligence design

- `ProductFeature`, `PullRequest`, `Release`, `Deployment`, and mapping tables establish traceability from engineering changes to product areas.
- PR-to-feature and release-to-feature mappings support platforms and change summaries.
- Release details aggregate mapped PRs, features, and deployment history.
- Release impact analysis compares funnel counts for configurable windows before and after a production deployment.
- Before/after rates report absolute and relative changes. The API explicitly labels evidence as temporal association rather than causation.
- The frontend consumes release, detail, deployment, feature, PR, and impact APIs; it does not use hardcoded metrics.

## Phase 4 and 5 design

- Feedback records preserve source, original text, timestamps, synthetic labels and processing metadata.
- Deterministic feedback processing supplies sentiment, topic, issue category, feature association and summary fallback; LLM enrichment remains optional.
- Issue clusters are grouped by topic and expose representative records, counts and timestamps.
- Experiments store randomized assignment metadata and treatment/control configuration.
- Two-proportion experiment analysis is deterministic, with Wilson-style/normal confidence support, p-values, and explicit sample-size limitations.
- The unified investigation endpoint retrieves events, releases and feedback evidence and returns evidence references plus limitations.

## Work Package 2 — LLM interpretation foundation

- `GeminiProvider` implements the provider interface over Gemini's `generateContent` REST API using existing `httpx`; credentials are sent in the backend-only `x-goog-api-key` header.
- `GEMINI_API_KEY` is optional at startup and stored as a Pydantic `SecretStr`. Real model calls without a configured key fail clearly. With `LLM_PROVIDER=auto` and no key, the built-in rules read the question instead, and every report names the interpreter that was used. `GEMINI_MODEL`, `LLM_TIMEOUT_SECONDS`, and `LLM_MAX_RETRIES` are independent settings.
- The provider uses bounded request timeouts, retries transient transport/429/5xx errors, maps terminal timeout/provider failures, and avoids returning provider response bodies that might expose sensitive data.
- `POST /api/v1/investigations/interpret` validates workspace/product access, supplies only the authorized product's feature/release catalog, parses model JSON into strict Pydantic intent schemas, and rejects unsupported metric, feature, release, or area references.
- Question text is treated as untrusted input. The prompt prohibits SQL/code generation and model output has no executable query path.
- Intent fields and proposed hypotheses are not facts. The interpretation-only endpoint marks evidence as not retrieved. The SPA uses the separate orchestration endpoint described below; it does not display AI proposals as database evidence.
- Provider tests use an injectable mock transport/provider. A real Gemini request requires an operator-provided key and has not been verified.

## Work Package 3 — Parameter-driven investigation flow

```text
Authenticated SPA
  POST /investigations/run { product_id, question }
    -> verify workspace/product access
    -> load authorized product feature, release, and observed event catalogs
    -> interpret question with optional Gemini provider
    -> validate metric, event/funnel references, date range, segment, cohort,
       feature, and release selections
    -> clarification_required (no analytics evidence query) OR
       deterministic authorized evidence queries
    -> one response separating input, interpretation, database evidence,
       statistical observations, and limitations
```

- `services/investigation_orchestration.py` maps event counts/unique users, sequential funnel and segment conversion, cohort retention, negative feedback volume, rolling event anomalies, and release/deployment before/after comparisons to deterministic SQL/analytics services.
- Event and feedback queries use the selected workspace, product, interpreted period, registered feature scope, and supported segment values. Funnel/cohort helpers remain deterministic and accept optional registered feature keys.
- Event names and funnel steps must exist in the selected product's observed event catalog; feature and release IDs must belong to that product. Pydantic validates timezone-aware ordered ranges. The default 30-day period is explicit in the response; anomaly windows and overall periods are bounded.
- A metric or filter combination unsupported by existing persisted data requests clarification rather than silently dropping the filter or switching to the old fixed funnel. Each evidence item also reports whether it has matching observations.
- Event/feedback source rows include sampled record IDs; release comparisons include release and deployment IDs. Cohort/funnel aggregates expose their metric definition and scope but cannot identify every contributor.
- `statistical_findings` contains rolling-baseline anomaly observations only, with `confirmed_product_issue: false`. `hypothesis_evaluation` is `performed` for questions about a change and `not_performed` for descriptive ones.
- The prior `/investigations/evidence` endpoint is deprecated and retained for existing clients. The SPA calls `/investigations/run`, not that fixed compatibility endpoint.
- Backend orchestration tests use the shared test fixture; it selects SQLite unless `MARKETOS_TEST_DATABASE_URL` identifies a dedicated PostgreSQL database ending in `_test`.

## Investigation graph

`services/investigation_graph.py` wraps the parameter-driven flow above:

```text
validate_and_measure -> diagnose (repeats at most a fixed number of times) -> evaluate -> verify_claims -> report
```

- Each node returns the next node. The runner stops after a fixed number of steps and saves one checkpoint per step (`investigation_checkpoints`), which `GET /investigations/{id}/checkpoints` returns.
- The runner is about forty lines of plain Python. LangGraph was not added: the graph has one loop, no parallel branches and no human pause, so a framework would add a dependency without removing code. Revisit this if a node needs to wait for a person or run elsewhere.
- `diagnostics.py` collects evidence for a question about a change: before and after, each funnel step, the affected group against everyone else, segments, the window before the change, the day the series shifts, visitor mix, payment failures, tracking gaps, what shipped, live experiments, and related feedback.
- `hypothesis_evaluation.py` tests fixed explanations against that evidence. Each check supports, contradicts or is inconclusive and names its evidence. Verdicts are `supported`, `contradicted` or `indeterminate`. `supported` means consistent with the data, and `causal_status` never claims more than association.
- Explanations suggested by a model are only marked as evaluated when they match one of the testable kinds.
- `verify_claims` drops any claim whose evidence IDs are missing from the report.
- Several comparisons at once use Holm correction. Funnel comparisons use a two-proportion z-test, with Fisher's exact test for small counts.

## Feedback search

`semantic_search.py` ranks feedback by shared words, word parts and a small synonym list, computed on request over at most 5,000 recent records. It has no vector index and no embedding model. That covers the sample and small workspaces without a new service. It will miss paraphrases outside the synonym list; the labelled search set in `evaluation.py` includes one such miss. pgvector or Qdrant becomes worthwhile when a workspace outgrows the cap or an embedding model is available.

## Operations

- API keys are stored as hashes, can only add events and feedback, and can be revoked. An audit log records API keys, imports, GitHub syncs, experiment results, investigations and deletions.
- GitHub sync uses a token for one request and never stores it. Webhooks are verified with an HMAC secret derived for each product.
- `/health` reports that the process runs; `/ready` also checks the database.
- The root `Dockerfile` serves the web app and API from one origin.

## Browser demo

`apps/browser-demo` builds a static site that needs no server. The page replaces `fetch` for `/api/v1` with messages to a worker, which passes them to the same FastAPI application. Differences from a deployment: SQLite instead of PostgreSQL, newer library versions (listed in its `requirements.txt`), PBKDF2 instead of bcrypt, one request at a time, no rate limits, and no outbound requests. Data stays in the visitor's browser.

## Boundaries

Metrics are always calculated by deterministic backend code. A language model may only turn a question into a validated plan. It never writes SQL, supplies numbers or decides a verdict.
