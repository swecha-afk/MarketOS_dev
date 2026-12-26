import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.database import SessionLocal
from app.models import (
    Experiment,
    ExperimentStatus,
    FeedbackRecord,
    Product,
    Workspace,
)
from app.services.feedback_processing import process_feedback_text


FEEDBACK_TEMPLATES = [
    ("support", "The payment page keeps freezing and payment failed for my order.", "payment"),
    ("app_store", "Checkout is slow and I cannot complete address submission.", "checkout"),
    ("survey", "Onboarding was confusing and I could not find the account setup.", "onboarding"),
    ("support", "Search is great and the results are now much easier to use.", "search"),
    ("interview", "Prices are clear but checkout could be simpler.", "pricing"),
]


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate deterministic ShopEase feedback and experiments.")
    parser.add_argument("--workspace-slug", default="shopease")
    parser.add_argument("--count", type=int, default=500)
    args = parser.parse_args()
    if args.count < 1:
        parser.error("--count must be at least 1")

    with SessionLocal() as db:
        workspace = db.scalar(select(Workspace).where(Workspace.slug == args.workspace_slug))
        if workspace is None:
            raise SystemExit("Create or seed the ShopEase workspace first")
        product = db.scalar(select(Product).where(Product.workspace_id == workspace.id, Product.slug == "store"))
        if product is None:
            raise SystemExit("Create or seed the ShopEase Store product first")

        now = datetime(2026, 12, 23, tzinfo=timezone.utc)
        inserted = 0
        for index in range(args.count):
            source, text, expected_feature = FEEDBACK_TEMPLATES[index % len(FEEDBACK_TEMPLATES)]
            submitted_at = now - timedelta(days=index % 45, hours=index % 12)
            processed = process_feedback_text(text)
            record = FeedbackRecord(
                workspace_id=workspace.id,
                product_id=product.id,
                feedback_id=f"synthetic-feedback-{index + 1}",
                source=source,
                text=text,
                submitted_at=submitted_at,
                is_synthetic=True,
                sentiment=processed["sentiment"],
                sentiment_confidence=processed["sentiment_confidence"],
                primary_topic=processed["primary_topic"],
                topics=processed["topics"],
                issue_category=processed["issue_category"],
                feature_key=processed["feature_key"] or expected_feature,
                feature_confidence=processed["feature_confidence"],
                processing_status="processed",
                summary=processed["summary"],
                metadata_={
                    "synthetic": True,
                    "ground_truth_feature": expected_feature,
                    "generator_seed": 42,
                },
            )
            existing = db.scalar(
                select(FeedbackRecord.id).where(
                    FeedbackRecord.workspace_id == workspace.id,
                    FeedbackRecord.feedback_id == record.feedback_id,
                )
            )
            if existing is None:
                db.add(record)
                inserted += 1

        experiments = [
            ("checkout-redesign", "Checkout redesign", "checkout_completion", "checkout"),
            ("search-ranking", "Search ranking", "search_to_purchase", "search"),
            ("onboarding-flow", "Onboarding flow", "retention", "onboarding"),
            ("payment-retry", "Payment retry", "payment_success", "payment"),
        ]
        for index, (key, name, metric, feature) in enumerate(experiments):
            existing = db.scalar(
                select(Experiment.id).where(
                    Experiment.workspace_id == workspace.id,
                    Experiment.product_id == product.id,
                    Experiment.experiment_key == key,
                )
            )
            if existing is None:
                db.add(Experiment(
                    workspace_id=workspace.id,
                    product_id=product.id,
                    experiment_key=key,
                    name=name,
                    hypothesis=f"{name} improves {metric} without a guardrail regression.",
                    description=f"Reproducible synthetic experiment for {feature}.",
                    start_at=now - timedelta(days=30 - index * 2),
                    end_at=now - timedelta(days=16 - index * 2),
                    control_group="control",
                    treatment_groups=["treatment"],
                    primary_metric=metric,
                    secondary_metrics=["guardrail_completion"],
                    assignment={"randomized": True, "unit": "user", "seed": 42},
                    status=ExperimentStatus.completed,
                ))
        db.commit()
    print(f"Generated or retained {args.count} ShopEase feedback records and 4 experiments.")


if __name__ == "__main__":
    main()
