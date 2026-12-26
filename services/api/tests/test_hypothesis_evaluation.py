"""Diagnosis on small, hand-built datasets with a known answer."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import (
    Deployment,
    DeploymentEnvironment,
    DeploymentStatus,
    Product,
    ProductEvent,
    Release,
    ReleaseStatus,
    Workspace,
)
from app.schemas import InvestigationQuestionIntent
from app.services.hypothesis_evaluation import claim_is_supported
from app.services.investigation_graph import Checkpoint, State, run_graph, run_investigation_graph

NOW = datetime(2026, 6, 30, 12, tzinfo=timezone.utc)
STEPS = ["checkout_started", "payment_completed"]


def build(rates, users_per_day=30, deployed_days_ago=10, other_release_days_ago=None):
    """rates(days_ago, operating_system) gives the conversion probability, applied exactly rather than at random."""
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = Session(engine)
    workspace = Workspace(name="T", slug="t")
    db.add(workspace)
    db.flush()
    product = Product(workspace_id=workspace.id, name="T", slug="t")
    db.add(product)
    db.flush()
    releases = []
    for version, days in [("1.0", deployed_days_ago), ("1.1", other_release_days_ago)]:
        if days is not None:
            release = Release(workspace_id=workspace.id, product_id=product.id, name=f"Release {version}", version=version,
                              status=ReleaseStatus.deployed, released_at=NOW - timedelta(days=days))
            db.add(release)
            db.flush()
            db.add(Deployment(release_id=release.id, environment=DeploymentEnvironment.production, status=DeploymentStatus.succeeded,
                              deployed_at=release.released_at))
            releases.append(release)
    for day in range(40):
        days_ago = 39.5 - day
        for system in ("Android", "iOS"):
            converting = round(rates(days_ago, system) * users_per_day)
            for number in range(users_per_day):
                user = f"{system}-{day}-{number}"
                for offset, name in enumerate(STEPS[: 2 if number < converting else 1]):
                    identifier = f"{user}-{offset}"
                    db.add(ProductEvent(
                        id=identifier, workspace_id=workspace.id, product_id=product.id, event_id=identifier, event_name=name, user_id=user, session_id=user,
                        operating_system=system, event_timestamp=NOW - timedelta(days=days_ago) + timedelta(minutes=offset), properties={}))
    db.commit()

    def ask(segments=(), release=True, hypotheses=()):
        intent = InvestigationQuestionIntent(
            objective="x", metrics=["release_impact"] if release else ["funnel_conversion"], funnel_steps=STEPS, question_type="diagnostic",
            expected_direction="decrease", release_ids=[releases[0].id] if release else [], segments=list(segments),
            hypotheses=[{"hypothesis": text, "evidence_to_check": ["events"]} for text in hypotheses])
        report, _ = run_investigation_graph(
            db, workspace_id=workspace.id, product_id=product.id, question="why", intent=intent, features=[], allowed_event_names=set(STEPS),
            interpreter="test", now=NOW)
        return report

    return ask


def verdict(report, kind):
    return next((item.verdict for item in report.hypotheses if item.kind == kind), None)


ANDROID = [{"dimension": "operating_system", "value": "Android"}]


def test_a_drop_limited_to_one_segment_after_the_release_is_supported():
    report = build(lambda age, system: 0.3 if age < 10 and system == "Android" else 0.6)(ANDROID)
    assert verdict(report, "release_change") == "supported"
    assert verdict(report, "segment_concentration") == "supported"


def test_no_change_contradicts_the_release():
    report = build(lambda age, system: 0.6)(ANDROID)
    assert verdict(report, "release_change") == "contradicted"
    assert "doesn't show a significant drop" in report.headline


def test_an_increase_is_reported_as_the_opposite_of_the_question():
    report = build(lambda age, system: 0.8 if age < 10 else 0.5)()
    assert "opposite" in report.headline


def test_a_decline_already_under_way_is_not_blamed_on_the_release():
    report = build(lambda age, system: 0.9 if age > 20 else 0.6 if age > 10 else 0.3)()
    assert verdict(report, "existing_trend") == "supported"
    assert verdict(report, "release_change") != "supported"
    assert report.conflicts or verdict(report, "release_change") == "indeterminate"


def test_two_releases_close_together_cannot_be_separated():
    report = build(lambda age, system: 0.3 if age < 10 else 0.6, other_release_days_ago=9)()
    release = next(item for item in report.hypotheses if item.kind == "release_change")
    assert any("can't be separated" in check.statement for check in release.checks)
    assert release.strength != "strong"


def test_too_little_data_widens_once_and_then_refuses_to_conclude():
    report = build(lambda age, system: 0.0 if age < 10 else 1.0, users_per_day=1)(ANDROID)
    assert report.status == "insufficient_evidence"
    assert [step.node for step in report.trace].count("diagnose") <= 3
    assert not any(item.verdict == "supported" and item.kind != "tracking_gap" for item in report.hypotheses)


def test_without_a_named_release_the_graph_finds_the_deployment():
    report = build(lambda age, system: 0.3 if age < 10 else 0.6)(release=False)
    assert any(step.status == "looped" for step in report.trace)
    assert verdict(report, "release_change") == "supported"


def test_model_hypotheses_are_tested_not_trusted():
    report = build(lambda age, system: 0.6)(ANDROID, hypotheses=["Moon phases changed shopper mood", "The release broke checkout"])
    proposed = [item for item in report.hypotheses if item.origin == "model"]
    assert proposed and all(item.verdict != "supported" for item in proposed)


def test_a_claim_with_a_number_missing_from_its_evidence_is_rejected():
    evidence = [{"label": "Rate", "value": {"rate": 0.405, "users": 200}}]
    assert claim_is_supported("Conversion was 40.5% of 200 users", evidence)
    assert not claim_is_supported("Conversion was 41.5% of 200 users", evidence)
    assert not claim_is_supported("Conversion was 40.5%", [])


def test_the_graph_stops_at_its_step_limit():
    import pytest

    state = State(db=None, workspace_id="", product_id="", question="", intent=InvestigationQuestionIntent(objective="x"), features=[], event_names=set(), now=NOW)
    with pytest.raises(RuntimeError, match="step limit"):
        run_graph({"a": lambda _: ("a", "looped", "")}, "a", state, max_steps=4)
    assert len(state.checkpoints) == 4 and isinstance(state.checkpoints[0], Checkpoint)
