"""Bounded, checkpointed investigation graph.

interpret ─▶ validate_and_measure ─┬─▶ report                     (descriptive questions)
                                   └─▶ diagnose ⟲ ─▶ evaluate ─▶ verify_claims ─▶ report

`diagnose` may loop at most twice: once to widen a window that holds too few users, and once to
re-anchor on a deployment that coincides with the shift found in the data. The graph is small and
deterministic, so it uses this ~60-line runner rather than an agent framework. Each node records
a checkpoint, and no node lets a model produce numbers or queries.
"""

import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Deployment, DeploymentEnvironment, DeploymentStatus, ProductFeature, Release
from app.schemas import (
    InvestigationCitation,
    InvestigationClaim,
    InvestigationEvidence,
    InvestigationQuestionIntent,
    InvestigationRunResponse,
    InvestigationTraceStep,
)
from app.services.diagnostics import DiagnosticFacts, as_utc, collect_diagnostics, segment_label
from app.services.hypothesis_evaluation import (
    assess_sufficiency,
    build_claims,
    build_headline,
    build_next_steps,
    claim_is_supported,
    evaluate_hypotheses,
    find_conflicts,
    funnel_name,
    p_text,
    pct,
    sentence,
)
from app.services.investigation_orchestration import run_parameterized_investigation
from app.services.statistical_analysis import ADEQUATE_SAMPLE

DEFAULT_WINDOW_DAYS = 14
MAX_WINDOW_DAYS = 42
MAX_STEPS = 12
END = "end"


@dataclass
class Checkpoint:
    node: str
    status: str
    detail: str
    duration_ms: float
    state: dict[str, Any]


@dataclass
class State:
    db: Session
    workspace_id: str
    product_id: str
    question: str
    intent: InvestigationQuestionIntent
    features: Sequence[ProductFeature]
    event_names: set[str]
    now: datetime
    response: Optional[InvestigationRunResponse] = None
    facts: Optional[DiagnosticFacts] = None
    release: Optional[Release] = None
    deployment: Optional[Deployment] = None
    window_days: float = DEFAULT_WINDOW_DAYS
    widened: bool = False
    reanchored: bool = False
    next_diagnosis: Optional[str] = None
    checkpoints: list[Checkpoint] = field(default_factory=list)


Node = Callable[[State], tuple[str, str, str]]  # returns (next node, status, detail)


def run_graph(nodes: dict[str, Node], start: str, state: State, max_steps: int = MAX_STEPS) -> State:
    current = start
    for _ in range(max_steps):
        if current == END:
            return state
        began = time.perf_counter()
        following, status, detail = nodes[current](state)
        state.checkpoints.append(Checkpoint(
            node=current, status=status, detail=detail[:1000],
            duration_ms=round((time.perf_counter() - began) * 1000, 2),
            state={
                "next": following, "evidence_count": len(state.facts.evidence) if state.facts else len(state.response.evidence) if state.response else 0,
                "window_days": state.window_days, "release_id": state.release.id if state.release else None,
                "response_status": state.response.status if state.response else None,
            },
        ))
        current = following
    if current != END:
        raise RuntimeError("The investigation graph exceeded its step limit")
    return state


def is_diagnostic(intent: InvestigationQuestionIntent) -> bool:
    return (
        intent.question_type == "diagnostic"
        and len(intent.funnel_steps) >= 2
        and bool({"funnel_conversion", "release_impact"} & set(intent.metrics))
        and all(segment.value is not None for segment in intent.segments)
    )


def _production_deployment(db: Session, release: Release) -> Optional[Deployment]:
    return db.scalar(
        select(Deployment).where(
            Deployment.release_id == release.id,
            Deployment.environment == DeploymentEnvironment.production,
            Deployment.status.in_([DeploymentStatus.succeeded, DeploymentStatus.in_progress, DeploymentStatus.rolled_back]),
        ).order_by(Deployment.deployed_at.desc()).limit(1)
    )


def measure(state: State) -> tuple[str, str, str]:
    diagnostic = is_diagnostic(state.intent)
    state.response = run_parameterized_investigation(
        state.db, workspace_id=state.workspace_id, product_id=state.product_id, question=state.question,
        intent=state.intent, features=state.features, allowed_event_names=state.event_names, diagnostic=diagnostic,
    )
    if state.response.status == "clarification_required":
        return "report", "completed", "The plan needs clarification, so nothing was measured."
    if not diagnostic:
        return "report", "completed", f"Measured {len(state.response.evidence)} evidence item(s)."
    if "release_impact" in state.intent.metrics:
        release = state.db.scalar(select(Release).where(
            Release.id == state.intent.release_ids[0], Release.workspace_id == state.workspace_id,
            Release.product_id == state.product_id))
        deployment = _production_deployment(state.db, release) if release else None
        problem = None
        if release is None:
            problem = "The selected release is unavailable for this product."
        elif deployment is None:
            problem = f"{release.name} has no production deployment, so there is no before and after to compare. Which deployed release should be used?"
        elif as_utc(deployment.deployed_at) >= state.now - timedelta(hours=12):
            problem = f"{release.name} reached production less than 12 hours ago. Ask again once users have had time to complete the funnel."
        if problem:
            state.response.status = "clarification_required"
            state.response.clarification_questions = [problem]
            return "report", "completed", problem
        state.release, state.deployment = release, deployment
    return "diagnose", "completed", "The question asks why a metric changed, so a diagnosis is needed."


def diagnose(state: State) -> tuple[str, str, str]:
    intent = state.intent
    explicit = intent.time_range
    end = min(explicit.end_at, state.now) if explicit else state.now
    if state.deployment is not None:
        boundary = as_utc(state.deployment.deployed_at)
        if explicit and explicit.start_at < boundary < explicit.end_at and not state.widened:
            before_days = (boundary - explicit.start_at).total_seconds() / 86400
        else:
            before_days = state.window_days
            end = min(state.now, boundary + timedelta(days=state.window_days))
            if explicit is None and not state.widened:
                # Match the shorter side, so both windows give users the same chance to convert.
                before_days = min(before_days, max((end - boundary).total_seconds() / 86400, 3))
    elif explicit and not state.widened:
        boundary = explicit.start_at
        before_days = max((end - boundary).total_seconds() / 86400, 1)
    else:
        boundary, before_days = end - timedelta(days=state.window_days), state.window_days
    sign = 1 if intent.expected_direction == "increase" else -1
    area_keys = {f.key for f in state.features if intent.product_area and f.area == intent.product_area}
    state.facts = facts = collect_diagnostics(
        state.db, workspace_id=state.workspace_id, product_id=state.product_id, question=state.question,
        steps=intent.funnel_steps, filters={s.dimension: s.value for s in intent.segments if s.value is not None},
        feature_keys=sorted(set(intent.feature_keys) or area_keys) if "release_impact" not in intent.metrics else [],
        event_names=state.event_names, sign=sign, boundary=boundary, before_days=before_days, after_end=end,
        release=state.release, deployment=state.deployment,
    )
    counts = [facts.primary[side]["entered_users"] for side in ("before", "after")] if facts.primary else [0, 0]
    described = f"Compared {counts[0]:,} users before with {counts[1]:,} after for {segment_label(facts.filters)}."
    if min(counts) < ADEQUATE_SAMPLE and not state.widened and before_days < MAX_WINDOW_DAYS:
        room_after = (state.now - boundary).total_seconds() / 86400 > (end - boundary).total_seconds() / 86400 + 0.5
        if room_after or counts[0] < ADEQUATE_SAMPLE:
            state.widened = True
            state.window_days = min(MAX_WINDOW_DAYS, max(before_days * 2, DEFAULT_WINDOW_DAYS * 2))
            return "diagnose", "looped", f"{described} That is a small sample, so the window is widened to {state.window_days:.0f} days."
    if state.release is None and not state.reanchored and facts.shift and facts.shift["deployments_nearby"]:
        nearest = facts.shift["deployments_nearby"][-1]
        release = state.db.get(Release, nearest["release_id"])
        deployment = state.db.get(Deployment, nearest["deployment_id"])
        if (state.now - as_utc(deployment.deployed_at)) > timedelta(days=3):
            state.reanchored = True
            state.release, state.deployment = release, deployment
            return "diagnose", "looped", (
                f"{described} The series shifts on {facts.shift['day']}, close to {release.version}, so the comparison is repeated around that deployment.")
    return "evaluate", "completed", f"{described} Collected {len(facts.evidence)} evidence items."


def evaluate(state: State) -> tuple[str, str, str]:
    facts, response = state.facts, state.response
    evaluated = evaluate_hypotheses(facts, [item.hypothesis for item in state.intent.hypotheses])
    sufficiency = assess_sufficiency(facts)
    if sufficiency.level == "insufficient":
        for item in evaluated:
            if item.verdict == "supported" and item.kind != "tracking_gap":
                item.verdict, item.strength = "indeterminate", "none"
                item.missing_evidence.insert(0, "A larger sample")
    descriptive = response.evidence
    offset = len(facts.evidence)
    for index, item in enumerate(descriptive, start=offset + 1):
        item.id = f"E{index}"
    response.evidence = [InvestigationEvidence(**item) for item in facts.evidence] + descriptive
    response.hypotheses, response.sufficiency = evaluated, sufficiency
    response.hypothesis_evaluation = "performed"
    response.conflicts = find_conflicts(evaluated, facts)
    response.claims = build_claims(facts, evaluated)
    response.citations = [InvestigationCitation(**item) for item in facts.citations]
    response.headline = build_headline(facts, evaluated, sufficiency)
    response.next_steps = build_next_steps(facts, evaluated, sufficiency)
    response.status = "insufficient_evidence" if sufficiency.level == "insufficient" else "completed"
    response.limitations = [
        "These comparisons are observational. “Supported” means consistent with the evidence, not proven as the cause.",
        "Segment and timing scans look at many slices. Segment p-values are Holm-corrected; the change-point day is exploratory.",
        "Users are attributed to their first funnel entry in each window, and those entering near the end had less time to finish.",
        "Feedback records carry no user segment, so feedback evidence covers all users.",
    ]
    tally = {verdict: sum(item.verdict == verdict for item in evaluated) for verdict in ("supported", "indeterminate", "contradicted")}
    return "verify_claims", "completed", (
        f"Tested {len(evaluated)} explanations: {tally['supported']} supported, {tally['indeterminate']} indeterminate, {tally['contradicted']} contradicted.")


def verify_claims(state: State) -> tuple[str, str, str]:
    """Drop any claim whose numbers can't be found in the evidence it cites."""
    claims = state.response.claims
    rejected = [claim for claim in claims if not claim.supported]
    state.response.claims = [claim for claim in claims if claim.supported]
    if rejected:
        state.response.limitations.append(f"{len(rejected)} generated claim(s) were withheld because they didn't match their evidence.")
    return "report", "completed", f"Checked {len(claims)} claims against their evidence; {len(rejected)} withheld."


def describe(response: InvestigationRunResponse) -> tuple[str, list[str]]:
    """One-sentence answer to a descriptive question, from measured values, with its evidence IDs."""
    if response.status == "clarification_required":
        return "More detail is needed before anything can be measured.", []
    if response.status == "insufficient_evidence" or not response.evidence:
        return "No matching data was found for this question in the selected period.", []
    first = response.evidence[0]
    value = first.value
    period = response.period
    days = round((period.end_at - period.start_at).total_seconds() / 86400) if period else None
    when = f" in the last {days} days" if response.period_source == "default_last_30_days" else ""
    ids = [first.id]
    if first.metric == "experiment_uplift":
        best = max(value["comparisons"], key=lambda item: abs(item["absolute_uplift"]))
        outcome = {"improved": "improved", "regressed": "worsened", "inconclusive": "did not clearly change"}[value["verdict"]]
        return (f"{first.label.split(' on ')[0]} {outcome} {value['metric'].replace('_', ' ')}: "
                f"{pct(value['control_rate'])} in control, {pct(best['treatment_rate'])} in {best['arm'].replace('_', ' ')} "
                f"({p_text(best['adjusted_p_value'])})."), ids
    if first.metric == "negative_feedback_volume":
        top = [row for row in value["by_feature"] if row["negative"]]
        lead = f" {sentence(top[0]['name'].replace('_', ' '))} has the most, with {top[0]['negative']:,}." if top else ""
        return f"{value['record_count']:,} of {value['total_records']:,} feedback records{when} were negative.{lead}", ids
    if any(item.metric == "segment_conversion" for item in response.evidence):
        rows = [item for item in response.evidence if item.metric == "segment_conversion" and item.value["entered_users"] >= 30]
        test = next((item for item in response.evidence if item.metric == "segment_difference"), None)
        if len(rows) >= 2 and test:
            rows.sort(key=lambda item: item.value["conversion_rate"])
            low, high = rows[0], rows[-1]
            name = funnel_name([step["event_name"] for step in low.value["steps"]]).lower()

            def label(item: InvestigationEvidence) -> str:
                raw = item.value["segment"] or "unknown"
                return {"new": "first-time users", "returning": "returning users"}.get(raw, raw.replace("_", " "))

            text = (f"{sentence(name)} is lowest for {label(low)} ({pct(low.value['conversion_rate'])}) and highest for "
                    f"{label(high)} ({pct(high.value['conversion_rate'])}).")
            text += (f" The difference between groups is significant ({p_text(test.value['p_value'])})." if test.value["p_value"] < 0.05
                     else f" The difference between groups isn't significant ({p_text(test.value['p_value'])}).")
            return text, [low.id, high.id, test.id]
        return "Fewer than two groups have at least 30 users, so they can't be compared.", ids
    if value.get("conversion_rate") is not None:
        name = funnel_name([step["event_name"] for step in value["steps"]])
        return f"{name}{when} is {pct(value['conversion_rate'])}: {value['converted_users']:,} of {value['entered_users']:,} users.", ids
    if first.metric == "anomaly_activity":
        name, findings = value["event_name"].replace("_", " "), response.statistical_findings
        if not findings:
            return f"No unusual days were found for {name}{when}.", ids
        peak = max(findings, key=lambda item: abs(item.observed_value - item.baseline_mean))
        day = peak.day.date().isoformat()
        text = (f"{sentence(name)} events were unusually {'high' if peak.direction == 'increase' else 'low'} on {day}: "
                f"{peak.observed_value:.0f}, against a usual {peak.baseline_mean:.1f} a day.")
        near = [item for item in value["deployments_within_two_days_before"] if item["anomaly_day"] == day]
        if near:
            closest = max(near, key=lambda item: item["deployed_at"] if item["deployed_at"][:10] < day else "")
            text += f" {closest['release_name']} ({closest['version']}) was deployed on {closest['deployed_at'][:10]}."
        else:
            text += " No production deployment was recorded in the two days before."
        return text, ids
    if first.source == "cohorts" and value.get("segments"):
        overall, falls, steady = value["overall"], [], []
        for item in (item for item in response.evidence if item.metric == "cohort_retention"):
            falling = [r for r in item.value["segments"] if r.get("statistically_significant") and r["change"] < 0]
            name = (item.value["dimension"] or "").replace("_", " ")
            if falling:
                row = falling[0]
                group = f" from {row['segment'].replace('_', ' ')}" if name == "acquisition channel" else f" with {name} {row['segment'].replace('_', ' ')}" if name else ""
                falls.append((row["change"], item.id, f"The share of new users{group} returning within 14 days fell from {pct(row['earlier']['rate'])} to {pct(row['recent']['rate'])}."))
            elif name:
                steady.append((0, item.id, f"No reliable decline is tied to one {name}."))
        if falls:
            ordered = sorted(falls) + steady
            return " ".join(text for _, _, text in ordered), [identifier for _, identifier, _ in ordered]
        if overall and overall["earlier"]["rate"] is not None and overall["recent"]["rate"] is not None:
            return (f"No group shows a reliable decline. Overall, the share of new users returning within 14 days went from "
                    f"{pct(overall['earlier']['rate'])} to {pct(overall['recent']['rate'])}."), ids
    if first.source == "cohorts" and value.get("cohorts"):
        week_one = [(row["users"], period["active_users"]) for row in value["cohorts"] for period in row["periods"]
                    if period["period_index"] == 1 and period["complete"]]
        users = sum(size for size, _ in week_one)
        if users:
            returned = sum(active for _, active in week_one)
            return f"{pct(returned / users)} of users came back the week after they first appeared ({returned:,} of {users:,}).", ids
        return f"{sum(row['users'] for row in value['cohorts']):,} users across {len(value['cohorts'])} weekly cohorts, but no cohort is old enough to measure a return.", ids
    if "unique_users" in value:
        return f"{value['unique_users']:,} different users had a {value['event_name'].replace('_', ' ')} event{when}.", ids
    if "event_count" in value:
        return f"{value['event_count']:,} {value['event_name'].replace('_', ' ')} events were recorded{when}.", ids
    if value.get("comparison"):
        change = value["comparison"]
        word = "changed" if change["statistically_significant"] else "did not change significantly"
        return (f"Conversion {word} around {value['release_name']}: {pct(value['before']['conversion_rate'])} to "
                f"{pct(value['after']['conversion_rate'])}."), ids
    return f"{len(response.evidence)} measurements were retrieved.", []


def report(state: State) -> tuple[str, str, str]:
    response = state.response
    if response.headline is None:
        response.headline, ids = describe(response)
        if ids:
            cited = [item.model_dump() for item in response.evidence if item.id in ids]
            cited += [{"label": "", "value": item.model_dump()} for item in response.statistical_findings]
            if response.period:
                cited.append({"label": "", "value": {"days": round((response.period.end_at - response.period.start_at).total_seconds() / 86400)}})
            if claim_is_supported(response.headline, cited):
                response.claims = [InvestigationClaim(id="C1", text=response.headline, kind="observation", evidence_ids=ids, supported=True)]
    return END, "completed", f"Report ready with {len(response.evidence)} evidence item(s)."


NODES: dict[str, Node] = {
    "validate_and_measure": measure,
    "diagnose": diagnose,
    "evaluate": evaluate,
    "verify_claims": verify_claims,
    "report": report,
}


def run_investigation_graph(
    db: Session,
    *,
    workspace_id: str,
    product_id: str,
    question: str,
    intent: InvestigationQuestionIntent,
    features: Sequence[ProductFeature],
    allowed_event_names: set[str],
    interpreter: str,
    interpret_ms: float = 0.0,
    now: Optional[datetime] = None,
) -> tuple[InvestigationRunResponse, list[Checkpoint]]:
    state = State(
        db=db, workspace_id=workspace_id, product_id=product_id, question=question, intent=intent,
        features=features, event_names=allowed_event_names, now=now or datetime.now(timezone.utc),
    )
    state.checkpoints.append(Checkpoint(
        node="interpret", status="completed", duration_ms=round(interpret_ms, 2),
        detail=f"{interpreter} mapped the question to: {', '.join(intent.metrics) or 'no supported metric'}.",
        state={"intent": intent.model_dump(mode="json")},
    ))
    run_graph(NODES, "validate_and_measure", state)
    response = state.response
    response.interpreter = interpreter
    response.trace = [
        InvestigationTraceStep(sequence=index, node=item.node, status=item.status, detail=item.detail, duration_ms=item.duration_ms)
        for index, item in enumerate(state.checkpoints, start=1)
    ]
    return response, state.checkpoints
