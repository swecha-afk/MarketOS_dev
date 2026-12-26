"""Score the investigator on labelled ShopEase data, across several generated datasets.

    PYTHONPATH=. python scripts/evaluate_investigations.py --seeds 1 2 3 4 5 [--details]

Uses a throwaway in-memory SQLite database. Exits non-zero below the thresholds, so CI can use it.
"""

import argparse
import json
import sys

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.routes.insights import evaluate_product
from app.database import Base
from app.models import Workspace
from app.services.demo_data import seed_demo

MINIMUM = {"intent_accuracy": 0.95, "answer_accuracy": 0.85, "hypothesis_accuracy": 0.85, "citation_coverage": 1.0, "retrieval_hit_rate_at_3": 0.85}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3, 4, 5])
    parser.add_argument("--details", action="store_true")
    arguments = parser.parse_args()
    summaries = []
    for seed in arguments.seeds:
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            workspace = Workspace(name="Evaluation", slug="evaluation")
            db.add(workspace)
            db.flush()
            product, _ = seed_demo(db, workspace.id, seed=seed)
            db.commit()
            result = evaluate_product(db, workspace, product.id)
        summaries.append(result["summary"])
        print(json.dumps({"seed": seed, **result["summary"]}))
        if arguments.details:
            for case in result["cases"]:
                if not (case["intent_correct"] and case["answer_correct"]) or case["hypotheses_wrong"]:
                    print("  MISS", json.dumps(case))
            for search in result["searches"]:
                if search["first_relevant_rank"] != 1:
                    print("  SEARCH", json.dumps(search))
    means = {name: sum(item[name] for item in summaries) / len(summaries) for name in summaries[0]}
    print(json.dumps({"mean": {name: round(value, 4) for name, value in means.items()}}))
    failures = [name for name, floor in MINIMUM.items() if means[name] < floor]
    if means["unsupported_claim_rate"] > 0:
        failures.append("unsupported_claim_rate")
    if failures:
        print("Below threshold:", ", ".join(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
