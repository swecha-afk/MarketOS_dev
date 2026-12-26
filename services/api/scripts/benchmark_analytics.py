"""Measure analytics latency on an isolated PostgreSQL database, with query plans.

    DATABASE_URL=postgresql+psycopg://user@host/marketos_bench_test PYTHONPATH=. \\
        python scripts/benchmark_analytics.py --events 10000 100000 1000000 2000000

The database name must end in `_test`; its tables are dropped and recreated. Prints JSON lines.
"""

import argparse
import json
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import Base
from app.models import Product, Workspace
from app.services.cohort_analytics import first_activity_cohorts, segment_retention
from app.services.diagnostics import collect_diagnostics
from app.services.funnel_analytics import daily_sequential_funnel_counts, funnel_counts_by_segment, sequential_funnel_counts
from app.services.local_interpreter import FUNNELS
from app.services.overview import build_overview

STEPS = FUNNELS["checkout"]
# Set-based generation: one row per event, about 8 events a session, 90 days.
GENERATE = """
INSERT INTO product_events (id, workspace_id, product_id, event_id, event_name, event_timestamp, user_id, session_id, device,
    operating_system, platform, app_version, country, user_type, acquisition_channel, properties)
SELECT 'b' || n || '-' || k, :workspace, :product, 'b' || n || '-' || k, (CAST(:names AS text[]))[k],
    CAST(:now AS timestamptz) - ((n * 7919) % 7776000) * interval '1 second' + k * interval '40 seconds', 'u' || (n * 31) % greatest(CAST(:sessions AS int) / 3, 1), 's' || n,
    (ARRAY['mobile','desktop','tablet'])[1 + n % 3], (ARRAY['Android','iOS','Windows','macOS'])[1 + n % 4], 'web', (ARRAY['2.8.0','2.9.0'])[1 + n % 2],
    (ARRAY['US','GB','IN','DE'])[1 + n % 4], (ARRAY['new','returning'])[1 + n % 2], (ARRAY['organic','paid_search','social','email'])[1 + n % 4], '{}'::json
FROM generate_series(1, CAST(:sessions AS bigint)) n CROSS JOIN generate_series(1, 7) k WHERE k <= 1 + (n * 2654435761 % 7)
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--events", type=int, nargs="+", default=[10_000, 100_000, 1_000_000])
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--plan", action="store_true", help="print EXPLAIN (ANALYZE, BUFFERS) for the seven-step funnel")
    arguments = parser.parse_args()
    url = make_url(get_settings().database_url)
    if url.get_backend_name() != "postgresql" or not (url.database or "").endswith("_test"):
        print("Refusing to run: DATABASE_URL must be a PostgreSQL database whose name ends in _test.", file=sys.stderr)
        return 2
    engine = create_engine(url, pool_size=12)
    now = datetime.now(timezone.utc)
    for target in arguments.events:
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            workspace = Workspace(name="Benchmark", slug="benchmark")
            db.add(workspace)
            db.flush()
            product = Product(workspace_id=workspace.id, name="Benchmark", slug="benchmark")
            db.add(product)
            db.commit()
            scope = {"workspace_id": workspace.id, "product_id": product.id}
            began = time.perf_counter()
            db.execute(text(GENERATE), {"workspace": workspace.id, "product": product.id, "names": STEPS, "now": now, "sessions": target // 4})
            db.commit()
            loaded = db.scalar(text("SELECT count(*) FROM product_events"))
            print(json.dumps({"events": loaded, "bulk_load_seconds": round(time.perf_counter() - began, 1)}))
        window = {"start_at": now - timedelta(days=30), "end_at": now}
        cases = {
            "funnel_7_steps_30d": lambda db: sequential_funnel_counts(db, steps=STEPS, **scope, **window),
            "daily_funnel_30d": lambda db: daily_sequential_funnel_counts(db, steps=["app_opened", "payment_completed"], **scope, **window),
            "funnel_by_os_30d": lambda db: funnel_counts_by_segment(db, dimension="operating_system", steps=STEPS, **scope, **window),
            "weekly_cohorts_30d": lambda db: first_activity_cohorts(db, cohort_periods=4, **scope, **window),
            "retention_by_channel_60d": lambda db: segment_retention(
                db, dimension="acquisition_channel", filters={}, start_at=now - timedelta(days=60), end_at=now, **scope),
            "full_diagnosis_3x14d": lambda db: collect_diagnostics(
                db, question="checkout", steps=STEPS, filters={"operating_system": "Android"}, feature_keys=[], event_names=set(STEPS), sign=-1,
                boundary=now - timedelta(days=14), before_days=14, after_end=now, **scope),
            "overview_page": lambda db: build_overview(db, now=now, **scope),
        }
        for statistics_state in ("before_analyze", "after_analyze"):
            if statistics_state == "after_analyze":
                with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
                    connection.execute(text("VACUUM ANALYZE product_events"))
            for name, run in cases.items():
                if statistics_state == "before_analyze" and name != "funnel_7_steps_30d":
                    continue
                times = []
                for _ in range(arguments.repeats):
                    with Session(engine) as db:
                        began = time.perf_counter()
                        run(db)
                        times.append((time.perf_counter() - began) * 1000)
                print(json.dumps({"events": loaded, "query": name, "statistics": statistics_state, "median_ms": round(statistics.median(times), 1), "max_ms": round(max(times), 1)}))

        def timed(_):
            with Session(engine) as db:
                began = time.perf_counter()
                result = cases["funnel_7_steps_30d"](db)
                return (time.perf_counter() - began) * 1000, tuple(result)

        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(timed, range(24)))
        print(json.dumps({"events": loaded, "query": "funnel_7_steps_30d", "parallel_clients": 8, "requests": 24, "identical_results": len({r for _, r in results}) == 1,
                          "median_ms": round(statistics.median(t for t, _ in results), 1), "max_ms": round(max(t for t, _ in results), 1)}))
        if arguments.plan:
            _print_plan(engine, lambda db: cases["funnel_7_steps_30d"](db))
    return 0


def _print_plan(engine, run) -> None:
    from sqlalchemy import event

    captured = []

    def capture(connection, cursor, statement, parameters, context, executemany):
        captured.append((statement, parameters))

    event.listen(engine, "before_cursor_execute", capture)
    with Session(engine) as db:
        run(db)
    event.remove(engine, "before_cursor_execute", capture)
    statement, parameters = captured[-1]
    with engine.connect() as connection:
        for row in connection.exec_driver_sql(f"EXPLAIN (ANALYZE, BUFFERS) {statement}", parameters):
            print("   ", row[0][:200])


if __name__ == "__main__":
    sys.exit(main())
