"""Experiment reports from persisted arm-level outcomes."""

from datetime import datetime, timezone
from typing import Any, Optional, Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Experiment, ExperimentArmOutcome, ProductEvent
from app.services.statistical_analysis import (
    MINIMUM_SAMPLE,
    bootstrap_uplift_interval,
    chi_square_test,
    fisher_exact_p_value,
    holm_adjust,
    regularized_gamma_q,
    required_sample_size_per_arm,
    two_proportion_comparison,
)


def stored_outcomes(db: Session, experiment: Experiment, metric: Optional[str] = None) -> list[ExperimentArmOutcome]:
    return list(db.scalars(
        select(ExperimentArmOutcome).where(
            ExperimentArmOutcome.experiment_id == experiment.id,
            ExperimentArmOutcome.metric == (metric or experiment.primary_metric),
        ).order_by(ExperimentArmOutcome.arm)
    ))


def upsert_outcomes(
    db: Session, experiment: Experiment, *, metric: str, arms: Sequence[tuple[str, int, int]], source: str, is_synthetic: bool
) -> list[ExperimentArmOutcome]:
    allowed = {experiment.control_group, *experiment.treatment_groups}
    unknown = sorted({arm for arm, _, _ in arms} - allowed)
    if unknown:
        raise ValueError(f"Unknown arm: {', '.join(unknown)}. This experiment has {', '.join(sorted(allowed))}.")
    existing = {item.arm: item for item in stored_outcomes(db, experiment, metric)}
    now = datetime.now(timezone.utc)
    for arm, participants, conversions in arms:
        item = existing.get(arm)
        if item is None:
            item = ExperimentArmOutcome(experiment_id=experiment.id, arm=arm, metric=metric)
            db.add(item)
        item.participants, item.conversions = participants, conversions
        item.source, item.is_synthetic, item.recorded_at = source, is_synthetic, now
    db.flush()
    return stored_outcomes(db, experiment, metric)


def outcomes_from_events(
    db: Session, experiment: Experiment, *, exposure_event: str, conversion_event: str
) -> list[tuple[str, int, int]]:
    """Derive arm counts from exposure events carrying experiment_key and variant properties.

    A user belongs to their first exposed variant. Users seen in more than one variant are
    excluded, because their outcome can't be attributed. Conversion must follow exposure.
    """
    scope = [ProductEvent.workspace_id == experiment.workspace_id, ProductEvent.product_id == experiment.product_id]
    end = experiment.end_at or datetime.now(timezone.utc)
    variant = ProductEvent.properties["variant"].as_string()
    actor = func.coalesce(ProductEvent.user_id, ProductEvent.anonymous_id)
    exposures: dict[str, tuple[str, datetime]] = {}
    mixed: set[str] = set()
    for identifier, arm, at in db.execute(
        select(actor, variant, func.min(ProductEvent.event_timestamp)).where(
            *scope, ProductEvent.event_name == exposure_event,
            ProductEvent.properties["experiment_key"].as_string() == experiment.experiment_key,
            ProductEvent.event_timestamp >= experiment.start_at, ProductEvent.event_timestamp <= end,
        ).group_by(actor, variant)
    ):
        if identifier in exposures:
            mixed.add(identifier)
        exposures[identifier] = (arm, at)
    converted = {
        identifier: at for identifier, at in db.execute(
            select(actor, func.max(ProductEvent.event_timestamp)).where(
                *scope, ProductEvent.event_name == conversion_event,
                ProductEvent.event_timestamp >= experiment.start_at, ProductEvent.event_timestamp <= end,
            ).group_by(actor))
    }
    counts: dict[str, list[int]] = {}
    for identifier, (arm, at) in exposures.items():
        if identifier in mixed or arm is None:
            continue
        cell = counts.setdefault(arm, [0, 0])
        cell[0] += 1
        cell[1] += identifier in converted and converted[identifier] > at
    return [(arm, participants, conversions) for arm, (participants, conversions) in sorted(counts.items())]


def build_experiment_report(experiment: Experiment, outcomes: Sequence[ExperimentArmOutcome]) -> dict[str, Any]:
    by_arm = {item.arm: item for item in outcomes}
    control = by_arm.get(experiment.control_group)
    treatments = [by_arm[arm] for arm in experiment.treatment_groups if arm in by_arm]
    if control is None:
        raise ValueError("No outcome is recorded for the control arm.")
    if not treatments:
        raise ValueError("No outcome is recorded for any treatment arm.")

    comparisons = []
    for item in treatments:
        cells = (control.participants, control.conversions, item.participants, item.conversions)
        result = two_proportion_comparison(
            control_count=cells[0], control_conversions=cells[1], treatment_count=cells[2], treatment_conversions=cells[3])
        fisher = fisher_exact_p_value(*cells)
        normal_ok = chi_square_test([(cells[0], cells[1]), (cells[2], cells[3])])["expected_counts_ok"]
        p_value = result["p_value"] if normal_ok else fisher
        effect = result["absolute_uplift"]
        comparisons.append({
            "arm": item.arm, "participants": item.participants, "conversions": item.conversions,
            "treatment_rate": result["treatment_rate"], "absolute_uplift": effect,
            "relative_uplift": result["relative_uplift"], "confidence_interval_95": result["confidence_interval_95"],
            "bootstrap_interval_95": bootstrap_uplift_interval(
                control_count=cells[0], control_conversions=cells[1], treatment_count=cells[2], treatment_conversions=cells[3]),
            "p_value": p_value, "fisher_p_value": fisher,
            "primary_test": "two_proportion_z" if normal_ok else "fisher_exact",
            "sample_size_adequacy": result["sample_size_adequacy"],
            "required_sample_per_arm": required_sample_size_per_arm(result["control_rate"], effect),
        })
    for item, adjusted in zip(comparisons, holm_adjust([item["p_value"] for item in comparisons])):
        item["adjusted_p_value"] = adjusted
        item["statistically_significant"] = adjusted < 0.05 and min(control.participants, item["participants"]) >= MINIMUM_SAMPLE

    # Equal allocation is only testable when the design says so; unequal designs are common.
    arms = [control, *treatments]
    ratio = {"tested": False, "detected": False, "p_value": None}
    if experiment.assignment.get("allocation", "equal") == "equal":
        total = sum(item.participants for item in arms)
        expected = total / len(arms)
        statistic = sum((item.participants - expected) ** 2 / expected for item in arms)
        p_ratio = regularized_gamma_q((len(arms) - 1) / 2, statistic / 2)
        ratio = {"tested": True, "detected": p_ratio < 0.001, "p_value": p_ratio}

    significant = [item for item in comparisons if item["statistically_significant"]]
    verdict = "inconclusive"
    if significant and not ratio["detected"]:
        best = max(significant, key=lambda item: item["absolute_uplift"])
        verdict = "improved" if best["absolute_uplift"] > 0 else "regressed"
    randomized = bool(experiment.assignment.get("randomized"))
    if ratio["detected"]:
        text = "The arms are far more uneven than an equal split should produce, so assignment may be broken. Fix that before trusting the result."
    elif verdict == "inconclusive":
        text = "The data doesn't separate the arms. This is not evidence that the change has no effect."
    elif randomized:
        text = f"The treatment {verdict} the metric. Assignment was randomized, so this supports a causal reading within the tested population."
    else:
        text = f"The treatment arm {verdict} on the metric, but assignment is not recorded as randomized, so other differences between groups could explain it."
    return {
        "experiment_id": experiment.id, "metric": control.metric, "control_arm": control.arm,
        "control_participants": control.participants, "control_conversions": control.conversions,
        "control_rate": control.conversions / control.participants, "comparisons": comparisons,
        "overall_chi_square": chi_square_test([(item.participants, item.conversions) for item in arms]),
        "sample_ratio_mismatch": ratio, "correction": "Holm" if len(comparisons) > 1 else "none (single comparison)",
        "verdict": verdict, "randomized": randomized, "is_synthetic": any(item.is_synthetic for item in arms),
        "interpretation": text,
    }
