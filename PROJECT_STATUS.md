# Project status

Last updated: 2026-12-26. This is the only current status document. The two audit files are historical.

## Summary

| Area | State |
| --- | --- |
| Accounts, workspaces, roles, CSRF, sessions | Done |
| Event ingestion, funnels, cohorts, unusual days | Done, checked on PostgreSQL up to 2 million events |
| Releases, features, deployments | Done |
| Customer feedback and search by meaning | Done, with the limits below |
| Experiment outcomes and analysis | Done |
| Investigations with tested explanations and linked evidence | Done |
| Labelled evaluation and step traces | Done, on synthetic data only |
| CSV import, API keys, GitHub releases, audit log, rate limits | Done; GitHub was tested with simulated replies only |
| Single-image deployment | Image built and run locally; not deployed to a host |
| Gemini question reading | Built, but never run against the real service |

## Verified on 2026-12-26

- Backend suite: 112 tests pass and 1 is skipped on SQLite; all 113 pass on PostgreSQL 16.
- PostgreSQL 16: migrations up, down, to base and up again; `alembic check` finds no difference from the models.
- Web app: 15 tests, type check, lint and production build pass. `npm audit` finds no known vulnerabilities in production dependencies.
- The root `Dockerfile` image: built, applied migrations, served the app against PostgreSQL, sent `Secure` cookies in production mode, and refused to start in production without a proper secret. The test build added only this machine's proxy certificate.
- Real browser (Chromium) against that image: demo, reports, ratings, reruns, deletion, search, CSV import, API keys, CSRF, HttpOnly cookie, CORS refusal, registration, login and logout. Nine pages and a report fit an iPhone 13 screen without sideways scrolling.
- Browser demo: starts in about 9 seconds here, answers the sample questions, and keeps data after a reload.
- The rewritten funnel query returned the same counts as the previous one in 750 comparisons on SQLite and 750 on PostgreSQL.

## Evaluation

22 questions over the sample data, for five random seeds, with the built-in rules:

| Measure | Result |
| --- | --- |
| Questions understood | 100% |
| Correct answers | 100% |
| Correct verdicts on explanations | 92.5% (87.5–100%) |
| Claims with evidence | 100% |
| Unsupported claims | 0% |
| Right feedback in the top 3 | 86% |

The questions were written together with the rules that read them, and the data is synthetic. These numbers catch regressions. They do not predict accuracy on other people's questions or data.

Known misses: the payment-failure explanation is sometimes left undecided on small samples when it should be ruled out, and a search for “money taken but order not confirmed” does not find the matching feedback.

Run it with `PYTHONPATH=. python scripts/evaluate_investigations.py --seeds 1 2 3 4 5` from `services/api`.

## PostgreSQL performance

Median milliseconds after `ANALYZE`, in one cloud container with PostgreSQL 16 on default settings:

| Query | 10k events | 100k | 1M | 2M |
| --- | ---: | ---: | ---: | ---: |
| Seven-step funnel, 30 days | 17 | 119 | 1,061 | 2,131 |
| Daily funnel | 5 | 24 | 196 | 365 |
| Funnel by operating system | 72 | 475 | 4,680 | 8,766 |
| Weekly cohorts | 7 | 23 | 1,070 | 1,058 |
| Retention by channel, 60 days | 27 | 279 | 2,425 | 3,957 |
| Full diagnosis of a change | 35 | 207 | 2,533 | 5,522 |
| Overview page | 26 | 126 | 934 | 1,831 |
| Funnel with 8 clients at once | 40 | 244 | 2,776 | 5,140 |

Parallel clients always got identical results. Most pages stay usable to about 1 million events. Beyond that, daily pre-aggregated tables are the next step. Reproduce with `scripts/benchmark_analytics.py`, which refuses a database whose name does not end in `_test`.

## Not verified

- Gemini with a real key. Only simulated replies were tested.
- GitHub import and webhooks against the live service.
- `render.yaml` on Render, and any deployment behind a public HTTPS address.
- `docker compose up` as a whole. The API image and web build were checked separately.
- Rate limits shared through Redis across several API processes.
- Browsers other than Chromium.

## Known limits

- Explanations are associations. The product never claims proof of a cause.
- Only the listed kinds of explanation are tested.
- The built-in rules understand a limited set of phrasings and ask for clarification otherwise.
- Feedback search has no embedding model. It uses shared words, word parts and a small synonym list.
- There are no scheduled reports, alerts, workspace invitations or single sign-on.

## Changed behaviour worth knowing

- “Checkout” no longer counts as a payments word, nor “payment” as a checkout word, so some feedback moves to a different topic. More phrases, such as “stuck” and “gave up”, count as negative.
- Viewers can run investigations but can no longer add or change data.
- `LLM_PROVIDER` defaults to `auto`. Without a Gemini key, questions are read by the built-in rules instead of failing.
- Release impact now applies the selected segments and stops at the end of the comparison window.
