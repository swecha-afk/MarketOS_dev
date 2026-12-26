# MarketOS

MarketOS answers questions such as “Why did checkout conversion fall after the latest release?” It measures what changed, tests possible explanations against product events, releases, experiments and customer feedback, and links every claim to its evidence.

## What it does

- **Investigate:** ask a question and get an answer, tested explanations, conflicting evidence, customer quotes and next steps.
- **Overview:** the week's numbers and changes worth a look.
- **Product Intelligence:** funnels, trends, segments, cohorts and unusual days.
- **Releases:** pull requests, features and deployments, with conversion before and after each release.
- **Customer Voice:** topics, sentiment and search by meaning.
- **Experiments:** results for each arm with intervals, corrected p-values and the sample size still needed.
- **Quality:** scores the answers against 22 questions with known results.
- **Data:** CSV import, API keys, GitHub releases and an activity log.

It works without a language model: built-in rules read the question. With a Gemini key, Gemini reads it instead. Numbers and verdicts always come from backend code. See [PROJECT_STATUS.md](PROJECT_STATUS.md) for what has been verified and [ARCHITECTURE.md](ARCHITECTURE.md) for how it works.

## Try it

Without a server (needs Node.js 22+ and Python 3.12+):

```bash
npm ci --prefix apps/web
cd apps/browser-demo
npm install
npm run build
python3 -m http.server 8200 -d dist
```

Open http://localhost:8200. The API runs inside the browser tab.

With Docker, set `MARKETOS_DEMO_MODE=true` in `.env`, start the services as below, and choose **Try the demo**.

## Deploy

The root `Dockerfile` builds one image that serves the web app and the API. It needs `DATABASE_URL` (PostgreSQL), `MARKETOS_ENV=production` and a `MARKETOS_JWT_SECRET` of at least 32 random characters.

```bash
docker build -t marketos .
docker run -p 8000:8000 -e DATABASE_URL=... -e MARKETOS_ENV=production -e MARKETOS_JWT_SECRET=... marketos
```

`render.yaml` describes the same setup for Render: create a Blueprint there from this repository. It turns demo mode on, so set `MARKETOS_DEMO_MODE` to `false` before storing real data. Production cookies need HTTPS.

## Local development

Prerequisites:

- Node.js 22+
- Python 3.12+
- Docker with Docker Compose

```bash
cp .env.example .env
docker compose up --build
```

- Frontend: http://localhost:5173
- API: http://localhost:8000
- OpenAPI: http://localhost:8000/docs

The API container applies Alembic migrations before starting. Register an account at `/register` and choose **Load the ShopEase sample**. For larger volumes, use the generator:

```bash
docker compose exec api python scripts/generate_synthetic_events.py --users 1000 --sessions-per-user 1
```

Scale the generator toward the 2-million-event demonstration target with approximately 100,000 users and four sessions each:

```bash
docker compose exec api python scripts/generate_synthetic_events.py --users 100000 --sessions-per-user 4 --batch-size 5000
```

The event total depends on each generated journey's realistic funnel drop-off rates. The generator is deterministic by seed and repeated runs with the same seed do not duplicate events.

Generate controlled journeys for funnel experiments and anomaly validation:

```bash
docker compose exec api python scripts/generate_synthetic_events.py --users 1000 --scenario checkout_abandonment
docker compose exec api python scripts/generate_synthetic_events.py --users 1000 --scenario payment_failure
```

Events include `user_registered` for identified users. The `_synthetic_scenario` property labels the scenario and affected/control group so synthetic ground truth can be separated from observed analytics.

Run the API without Docker (with PostgreSQL and Redis available):

```bash
python3 -m venv .venv
.venv/bin/pip install -r services/api/requirements.txt
cd services/api
PYTHONPATH=. ../../.venv/bin/alembic upgrade head
../../.venv/bin/uvicorn app.main:app --reload
```

Run tests:

```bash
.venv/bin/pip install -r services/api/requirements.txt
cd services/api
PYTHONPATH=. ../../.venv/bin/python -m pytest -q tests
cd ../../apps/web && npm install && npm test && npm run build && npm run lint
```

## Environment variables

Copy `.env.example` and set at least:

- `MARKETOS_JWT_SECRET`: random production secret.
- `DATABASE_URL`: PostgreSQL SQLAlchemy URL.
- `REDIS_URL`: Redis connection URL.
- `MARKETOS_CORS_ORIGINS`: comma-separated frontend origins.
- `LLM_PROVIDER`: `auto` (default: Gemini when a key is set, built-in rules otherwise), `gemini` or `rules`.
- `GEMINI_API_KEY`: optional Gemini key.
- `MARKETOS_DEMO_MODE`: `true` lets visitors open a private sample workspace without an account.
- `MARKETOS_RATE_LIMIT`: `false` turns off per-minute limits.
- `MARKETOS_WEB_DIST`: folder of the built web app for the API to serve.
- `GEMINI_MODEL`: Gemini model identifier (default `gemini-2.5-flash`).
- `LLM_TIMEOUT_SECONDS`: provider request timeout (default `20`).
- `LLM_MAX_RETRIES`: retry count for transient failures (default `2`).

Set the Gemini key only in the backend environment (or the root `.env` used by Docker Compose); it is never sent to the frontend. The interpretation endpoint is `POST /api/v1/investigations/interpret`, with JSON such as:

```json
{
  "product_id": "your-workspace-product-id",
  "question": "Why did checkout conversion decline for mobile users last week?"
}
```

It returns only the interpreted question. `POST /api/v1/investigations/run` takes the same body and returns the full report. No SQL generated by a model is executed. A real Gemini request has not been verified.

## Investigation and operations API

- `POST /api/v1/investigations/run`, `GET /api/v1/investigations`
- `GET/PATCH/DELETE /api/v1/investigations/{id}`, `POST .../rerun`, `GET .../checkpoints`
- `GET /api/v1/overview`, `POST /api/v1/quality/run`
- `POST /api/v1/imports/csv`
- `POST/GET /api/v1/api-keys`, `DELETE /api/v1/api-keys/{id}`, `GET /api/v1/audit-log`
- `POST /api/v1/integrations/github/sync`, `GET/POST /api/v1/integrations/github/webhook/{product_id}`
- `GET /api/v1/feedback/search`
- `PUT /api/v1/experiments/{id}/outcomes`, `POST .../outcomes/from-events`, `GET .../report`

Servers can send events and feedback with an API key in the `X-MarketOS-Key` header.

## Event and analytics API

- `POST /api/v1/products` and `GET /api/v1/products`
- `POST /api/v1/events` for a single event
- `POST /api/v1/events/batch` for up to 1,000 events per request
- `GET /api/v1/events` for filtered, paginated event records
- `POST /api/v1/analytics/funnel`
- `POST /api/v1/analytics/trends`
- `POST /api/v1/analytics/segments`
- `POST /api/v1/analytics/cohorts`
- `POST /api/v1/analytics/anomalies`

## Release Intelligence API

- `POST/GET /api/v1/releases/features`
- `POST/GET /api/v1/releases/pull-requests`
- `POST /api/v1/releases/pull-requests/{id}/features`
- `POST/GET /api/v1/releases`
- `POST /api/v1/releases/{id}/pull-requests`
- `POST /api/v1/releases/{id}/features`
- `POST /api/v1/releases/{id}/deployments`
- `GET /api/v1/releases/{id}`
- `POST /api/v1/releases/{id}/impact`

## Customer Voice and experiment APIs

- `POST/POST batch /api/v1/feedback`
- `GET /api/v1/feedback`
- `GET /api/v1/feedback/{id}`
- `GET /api/v1/feedback/clusters/list`
- `POST/GET /api/v1/experiments`
- `POST /api/v1/experiments/{id}/analysis`
- `POST /api/v1/investigations/evidence`

Generate the ShopEase engineering dataset after seeding the workspace and Store product:

```bash
cd services/api
PYTHONPATH=. python scripts/generate_engineering_data.py --workspace-slug shopease
```

The cohorts API accepts `cohort_definition` values `first_activity`, `registration`, and `first_purchase`. An ingested `user_registered` event records a tracked product user's registration timestamp; first-purchase cohorts use the first `payment_completed` event.

The SPA uses a `Secure` (in production), `HttpOnly`, `SameSite=Lax` cookie and never persists a JWT in browser storage. Cookie-authenticated mutations require a signed double-submit CSRF token obtained from `GET /api/v1/auth/csrf` and sent in `X-MarketOS-CSRF-Token`; existing bearer-token clients remain supported. Trend points count same-UTC-day sequential completion, and detected anomalies are statistical observations rather than confirmed issues.
