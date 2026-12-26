"""Deterministic evidence collection for diagnostic ("why did this change?") investigations.

One ordered scan of the funnel events yields per-user journeys for three adjacent windows:
prior, before and after. Every comparison below is computed from those journeys, so all the
numbers in one report share a single population and definition.

Definition: a user is attributed to the dimensions of their first funnel-entry event in a
window, and must complete the steps in strictly increasing time order inside that window.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Deployment,
    DeploymentEnvironment,
    DeploymentStatus,
    Experiment,
    ExperimentArmOutcome,
    ExperimentStatus,
    FeedbackRecord,
    ProductEvent,
    ProductFeature,
    PullRequest,
    Release,
    ReleaseFeature,
    ReleasePullRequest,
)
from app.services.semantic_search import HybridIndex, SearchDocument, tokens
from app.services.statistical_analysis import (
    MINIMUM_SAMPLE,
    difference_in_differences,
    fisher_exact_p_value,
    holm_adjust,
    two_proportion_comparison,
)

DIMENSIONS = ("device", "operating_system", "app_version", "country", "user_type", "acquisition_channel")
MIX_DIMENSIONS = ("device", "operating_system", "country", "user_type", "acquisition_channel")
CONFOUNDER_DAYS = 3


def as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


@dataclass(slots=True)
class Journey:
    dimensions: dict[str, Optional[str]]
    depth: int
    entered_at: datetime
    last_at: datetime


@dataclass
class Window:
    start_at: datetime
    end_at: datetime
    journeys: list[Journey] = field(default_factory=list)
    daily_events: dict[date, Counter] = field(default_factory=lambda: defaultdict(Counter))

    def select(self, predicate: Optional[Callable[[Journey], bool]] = None) -> list[Journey]:
        return self.journeys if predicate is None else [item for item in self.journeys if predicate(item)]


def matches(filters: dict[str, str]) -> Callable[[Journey], bool]:
    return lambda journey: all(journey.dimensions.get(name) == value for name, value in filters.items())


def step_counts(journeys: Sequence[Journey], steps: int) -> list[int]:
    reached = [0] * steps
    for journey in journeys:
        for index in range(journey.depth):
            reached[index] += 1
    return reached


def pair(journeys: Sequence[Journey], steps: int) -> tuple[int, int]:
    return len(journeys), sum(1 for journey in journeys if journey.depth == steps)


def load_windows(
    db: Session,
    *,
    workspace_id: str,
    product_id: str,
    steps: Sequence[str],
    bounds: Sequence[tuple[datetime, datetime]],
    feature_keys: Sequence[str] = (),
) -> list[Window]:
    """Load journeys for contiguous, ascending windows. Each is [start, end); the last includes its end."""
    windows = [Window(start, end) for start, end in bounds]
    filters = [
        ProductEvent.workspace_id == workspace_id,
        ProductEvent.product_id == product_id,
        ProductEvent.event_timestamp >= bounds[0][0],
        ProductEvent.event_timestamp <= bounds[-1][1],
        ProductEvent.event_name.in_(list(steps)),
    ]
    if feature_keys:
        filters.append(ProductEvent.properties["feature_key"].as_string().in_(list(feature_keys)))
    rows = db.execute(
        select(
            ProductEvent.user_id,
            ProductEvent.anonymous_id,
            ProductEvent.event_name,
            ProductEvent.event_timestamp,
            *(getattr(ProductEvent, name) for name in DIMENSIONS),
        )
        .where(*filters)
        .order_by(ProductEvent.event_timestamp, ProductEvent.id)
        .execution_options(yield_per=5000)
    )
    position = 0
    active: dict[tuple[str, Optional[str]], Journey] = {}
    for row in rows:
        user_id, anonymous_id, event_name, raw_time = row[0], row[1], row[2], row[3]
        at = as_utc(raw_time)
        while position < len(windows) - 1 and at >= windows[position + 1].start_at:
            position += 1
            active = {}
        window = windows[position]
        window.daily_events[at.date()][event_name] += 1
        actor = ("user", user_id) if user_id is not None else ("anonymous", anonymous_id)
        journey = active.get(actor)
        if journey is None:
            if event_name == steps[0]:
                journey = Journey(dict(zip(DIMENSIONS, row[4:])), 1, at, at)
                active[actor] = journey
                window.journeys.append(journey)
        elif journey.depth < len(steps) and event_name == steps[journey.depth] and at > journey.last_at:
            journey.depth += 1
            journey.last_at = at
    return windows


def compare(before: tuple[int, int], after: tuple[int, int]) -> Optional[dict[str, Any]]:
    if not before[0] or not after[0]:
        return None
    result = two_proportion_comparison(
        control_count=before[0], control_conversions=before[1],
        treatment_count=after[0], treatment_conversions=after[1],
    )
    p_value = result["p_value"]
    expected_low = min(
        count * share
        for count in (before[0], after[0])
        for share in (
            (before[1] + after[1]) / (before[0] + after[0]),
            1 - (before[1] + after[1]) / (before[0] + after[0]),
        )
    )
    test = "two_proportion_z"
    if expected_low < 5:
        p_value, test = fisher_exact_p_value(*before, *after), "fisher_exact"
    return {
        "before": {"entered_users": before[0], "converted_users": before[1], "conversion_rate": result["control_rate"]},
        "after": {"entered_users": after[0], "converted_users": after[1], "conversion_rate": result["treatment_rate"]},
        "absolute_change": result["absolute_uplift"],
        "relative_change": result["relative_uplift"],
        "confidence_interval_95": result["confidence_interval_95"],
        "p_value": p_value,
        "test": test,
        "statistically_significant": p_value < 0.05 and min(before[0], after[0]) >= MINIMUM_SAMPLE,
        "sample_size_adequacy": result["sample_size_adequacy"],
    }


def daily_series(windows: Sequence[Window], predicate, steps: int) -> list[dict[str, Any]]:
    days: dict[date, list[int]] = {}
    if windows:
        day = windows[0].start_at.date()
        while day <= windows[-1].end_at.date():
            days[day] = [0, 0]
            day += timedelta(days=1)
    for window in windows:
        for journey in window.select(predicate):
            bucket = days[journey.entered_at.date()]
            bucket[0] += 1
            bucket[1] += journey.depth == steps
    return [
        {"day": day.isoformat(), "entered_users": entered, "converted_users": converted,
         "conversion_rate": converted / entered if entered else None}
        for day, (entered, converted) in sorted(days.items())
    ]


def find_shift(series: Sequence[dict[str, Any]], sign: int, minimum_days: int = 4) -> Optional[dict[str, Any]]:
    """Largest single before/after split in the expected direction. Exploratory, not a formal test."""
    best = None
    for index in range(minimum_days, len(series) - minimum_days + 1):
        left, right = series[:index], series[index:]
        before = (sum(p["entered_users"] for p in left), sum(p["converted_users"] for p in left))
        after = (sum(p["entered_users"] for p in right), sum(p["converted_users"] for p in right))
        if min(before[0], after[0]) < MINIMUM_SAMPLE:
            continue
        result = two_proportion_comparison(
            control_count=before[0], control_conversions=before[1],
            treatment_count=after[0], treatment_conversions=after[1],
        )
        score = result["z_score"] * sign
        if best is None or score > best["z"]:
            best = {"day": series[index]["day"], "z": score}
    return best if best and best["z"] > 0 else None


def mix_decomposition(before: Sequence[Journey], after: Sequence[Journey], dimension: str, steps: int) -> dict[str, float]:
    """Kitagawa decomposition of a rate change into within-group rate and traffic-mix effects."""
    def table(journeys):
        cells: dict[Optional[str], list[int]] = defaultdict(lambda: [0, 0])
        for journey in journeys:
            cells[journey.dimensions.get(dimension)][0] += 1
            cells[journey.dimensions.get(dimension)][1] += journey.depth == steps
        return cells

    left, right = table(before), table(after)
    rate_effect = mix_effect = 0.0
    for value in left.keys() | right.keys():
        count_b, converted_b = left.get(value, (0, 0))
        count_a, converted_a = right.get(value, (0, 0))
        rate_b = converted_b / count_b if count_b else converted_a / count_a
        rate_a = converted_a / count_a if count_a else rate_b
        share_b, share_a = count_b / len(before), count_a / len(after)
        rate_effect += (share_b + share_a) / 2 * (rate_a - rate_b)
        mix_effect += (rate_b + rate_a) / 2 * (share_a - share_b)
    return {"rate_effect": rate_effect, "mix_effect": mix_effect}


def production_deployments(
    db: Session, *, workspace_id: str, product_id: str, start_at: datetime, end_at: datetime
) -> list[tuple[Deployment, Release]]:
    return [
        (deployment, release)
        for deployment, release in db.execute(
            select(Deployment, Release)
            .join(Release, Deployment.release_id == Release.id)
            .where(
                Release.workspace_id == workspace_id,
                Release.product_id == product_id,
                Deployment.environment == DeploymentEnvironment.production,
                Deployment.status.in_([
                    DeploymentStatus.succeeded, DeploymentStatus.in_progress, DeploymentStatus.rolled_back
                ]),
                Deployment.deployed_at >= start_at,
                Deployment.deployed_at <= end_at,
            )
            .order_by(Deployment.deployed_at)
        ).all()
    ]


@dataclass
class DiagnosticFacts:
    """Raw facts. `evidence` holds report-ready records; the other fields drive the evaluation."""

    steps: list[str]
    sign: int
    window_days: int
    filters: dict[str, str]
    release: Optional[Release] = None
    deployed_at: Optional[datetime] = None
    evidence: list[dict[str, Any]] = field(default_factory=list)
    ids: dict[str, str] = field(default_factory=dict)
    primary: Optional[dict[str, Any]] = None
    placebo: Optional[dict[str, Any]] = None
    did: Optional[dict[str, Any]] = None
    segments: list[dict[str, Any]] = field(default_factory=list)
    step_changes: list[dict[str, Any]] = field(default_factory=list)
    worst_step: Optional[dict[str, Any]] = None
    shift: Optional[dict[str, Any]] = None
    mix: Optional[dict[str, Any]] = None
    payment: Optional[dict[str, Any]] = None
    payment_available: bool = False
    tracking: dict[str, Any] = field(default_factory=dict)
    release_context: Optional[dict[str, Any]] = None
    other_deployments: list[dict[str, Any]] = field(default_factory=list)
    experiments: list[dict[str, Any]] = field(default_factory=list)
    feedback: Optional[dict[str, Any]] = None
    citations: list[dict[str, Any]] = field(default_factory=list)
    missing_dimension_share: float = 0.0

    def add(self, key: str, source: str, metric: str, label: str, value: dict[str, Any], *,
            definition: dict[str, Any], references: Sequence[str] = (), observed: bool = True) -> str:
        identifier = f"E{len(self.evidence) + 1}"
        self.ids[key] = identifier
        self.evidence.append({
            "id": identifier, "source": source, "metric": metric, "label": label, "value": value,
            "reference_ids": list(references), "definition": definition,
            "status": "observed" if observed else "insufficient_evidence",
        })
        return identifier


def segment_label(filters: dict[str, str]) -> str:
    if not filters:
        return "all users"
    names = {"new": "first-time", "returning": "returning"}
    ordered = sorted(filters.items(), key=lambda item: item[0] != "user_type")
    return " ".join(names.get(value, value.replace("_", " ")) for _, value in ordered) + " users"


def step_label(event_name: str) -> str:
    return event_name.replace("_", " ")


def collect_diagnostics(
    db: Session,
    *,
    workspace_id: str,
    product_id: str,
    question: str,
    steps: Sequence[str],
    filters: dict[str, str],
    feature_keys: Sequence[str],
    event_names: set[str],
    sign: int,
    boundary: datetime,
    before_days: float,
    after_end: datetime,
    release: Optional[Release] = None,
    deployment: Optional[Deployment] = None,
) -> DiagnosticFacts:
    steps = list(steps)
    total = len(steps)
    before_start = boundary - timedelta(days=before_days)
    prior_start = before_start - timedelta(days=before_days)
    bounds = [(prior_start, before_start), (before_start, boundary), (boundary, after_end)]
    scope = {"workspace_id": workspace_id, "product_id": product_id}
    prior, before, after = load_windows(
        db, steps=steps, bounds=bounds, feature_keys=feature_keys, **scope
    )
    facts = DiagnosticFacts(
        steps=steps, sign=sign, window_days=round(before_days), filters=dict(filters), release=release,
        deployed_at=as_utc(deployment.deployed_at) if deployment else None,
    )
    in_focus = matches(filters) if filters else None
    focus_before, focus_after = before.select(in_focus), after.select(in_focus)
    window_definition = {
        "function": "sequential_funnel", "steps": steps, "segment": filters or None,
        "feature_keys": list(feature_keys) or None,
        "before": [before_start.isoformat(), boundary.isoformat()],
        "after": [boundary.isoformat(), after_end.isoformat()],
        "unit": "distinct product users attributed to their first entry in each window",
    }
    references = []
    if release is not None and deployment is not None:
        references = [f"release:{release.id}", f"deployment:{deployment.id}"]

    # 1. Primary comparison
    facts.primary = compare(pair(focus_before, total), pair(focus_after, total))
    series = daily_series([before, after], in_focus, total)
    primary_value: dict[str, Any] = {
        **(facts.primary or {
            "before": {"entered_users": len(focus_before)}, "after": {"entered_users": len(focus_after)},
        }),
        "segment": segment_label(filters),
        "daily": series,
        "boundary": boundary.isoformat(),
        "interpretation": "Temporal association only; this comparison does not establish causality.",
    }
    if release is not None and facts.deployed_at:
        primary_value |= {"release_id": release.id, "release_name": release.name, "version": release.version,
                          "deployed_at": facts.deployed_at.isoformat()}
    facts.add(
        "primary", "releases" if release else "events", "release_impact" if release else "funnel_conversion",
        f"Conversion before and after {release.name + ' (' + release.version + ')' if release else boundary.date().isoformat()}",
        primary_value, definition=window_definition, references=references,
        observed=facts.primary is not None and facts.primary["before"]["entered_users"] > 0,
    )

    # 2. Where in the funnel
    counts_before, counts_after = step_counts(focus_before, total), step_counts(focus_after, total)
    for index in range(1, total):
        change = compare(
            (counts_before[index - 1], counts_before[index]), (counts_after[index - 1], counts_after[index])
        )
        if change:
            facts.step_changes.append({"from_step": steps[index - 1], "to_step": steps[index], **change})
    for item, adjusted in zip(facts.step_changes, holm_adjust([s["p_value"] for s in facts.step_changes])):
        item["adjusted_p_value"] = adjusted
        item["statistically_significant"] = adjusted < 0.05 and min(
            item["before"]["entered_users"], item["after"]["entered_users"]) >= MINIMUM_SAMPLE
    moved_steps = [s for s in facts.step_changes if s["statistically_significant"] and s["absolute_change"] * sign > 0]
    facts.worst_step = min(moved_steps, key=lambda s: s["adjusted_p_value"]) if moved_steps else None
    if total > 2 and facts.step_changes:
        facts.add(
            "steps", "events", "step_conversion", "Conversion at each funnel step, before and after",
            {"steps": facts.step_changes, "counts_before": counts_before, "counts_after": counts_after},
            definition={**window_definition, "correction": "Holm across steps"},
        )

    # 3. Comparison group and segment scan
    if filters:
        rest = lambda journey: not in_focus(journey)  # noqa: E731
        facts.did = difference_in_differences(
            affected_before=pair(focus_before, total), affected_after=pair(focus_after, total),
            comparison_before=pair(before.select(rest), total), comparison_after=pair(after.select(rest), total),
        )
        if facts.did:
            rest_before, rest_after = pair(before.select(rest), total), pair(after.select(rest), total)
            facts.did["comparison"] = {
                "before": {"entered_users": rest_before[0], "conversion_rate": rest_before[1] / rest_before[0]},
                "after": {"entered_users": rest_after[0], "conversion_rate": rest_after[1] / rest_after[0]},
            }
            facts.add(
                "did", "events", "difference_in_differences",
                f"Change for {segment_label(filters)} against everyone else", dict(facts.did),
                definition={**window_definition, "function": "difference_in_differences",
                            "comparison_group": "all users outside the selected segment"},
            )
    for dimension in DIMENSIONS:
        if dimension in filters:
            continue
        values = {j.dimensions.get(dimension) for j in focus_before} | {j.dimensions.get(dimension) for j in focus_after}
        if len(values) < 2 or len(values) > 25:
            continue
        for value in sorted(values, key=str):
            inside = lambda j, d=dimension, v=value: j.dimensions.get(d) == v  # noqa: E731
            cells = [
                pair([j for j in focus_before if inside(j)], total), pair([j for j in focus_after if inside(j)], total),
                pair([j for j in focus_before if not inside(j)], total), pair([j for j in focus_after if not inside(j)], total),
            ]
            if min(count for count, _ in cells) < MINIMUM_SAMPLE:
                continue
            result = difference_in_differences(
                affected_before=cells[0], affected_after=cells[1],
                comparison_before=cells[2], comparison_after=cells[3],
            )
            facts.segments.append({
                "dimension": dimension, "value": value, "before_users": cells[0][0], "after_users": cells[1][0],
                "before_rate": cells[0][1] / cells[0][0], "after_rate": cells[1][1] / cells[1][0],
                "change": result["affected_change"], "versus_rest": result["estimate"], "p_value": result["p_value"],
            })
    for item, adjusted in zip(facts.segments, holm_adjust([s["p_value"] for s in facts.segments])):
        item["adjusted_p_value"] = adjusted
        item["statistically_significant"] = adjusted < 0.05
    facts.segments.sort(key=lambda s: (s["versus_rest"] * sign <= 0, s["adjusted_p_value"], -abs(s["versus_rest"])))
    if facts.segments:
        facts.add(
            "segments", "events", "segment_scan", f"How the change differs by segment within {segment_label(filters)}",
            {"segments": facts.segments[:12], "segments_tested": len(facts.segments)},
            definition={**window_definition, "function": "difference_in_differences per segment value against the rest",
                        "minimum_users_per_cell": MINIMUM_SAMPLE, "correction": "Holm across all tested segments"},
        )

    # 4. Was it already moving, and when did it move?
    facts.placebo = compare(pair(prior.select(in_focus), total), pair(focus_before, total))
    if facts.placebo:
        facts.add(
            "placebo", "events", "prior_trend", "The same comparison one window earlier, before the change",
            dict(facts.placebo),
            definition={**window_definition, "before": [prior_start.isoformat(), before_start.isoformat()],
                        "after": [before_start.isoformat(), boundary.isoformat()]},
        )
    shift = find_shift(series, sign)
    if shift and shift["z"] >= 1.96:
        nearby = [
            {"release_id": other.id, "release_name": other.name, "version": other.version,
             "deployed_at": as_utc(item.deployed_at).isoformat(), "deployment_id": item.id}
            for item, other in production_deployments(
                db, start_at=datetime.fromisoformat(shift["day"]).replace(tzinfo=timezone.utc) - timedelta(days=2),
                end_at=datetime.fromisoformat(shift["day"]).replace(tzinfo=timezone.utc) + timedelta(days=2), **scope)
        ]
        facts.shift = {**shift, "deployments_nearby": nearby}
        facts.add(
            "shift", "events", "change_point", "Day the daily series shifts most",
            {"day": shift["day"], "z_score": round(shift["z"], 2), "deployments_nearby": nearby},
            definition={"function": "largest two-proportion split over the before and after windows",
                        "note": "Exploratory: the split was chosen from the data, so its z-score is optimistic."},
            references=[f"deployment:{item['deployment_id']}" for item in nearby],
        )

    # 5. Traffic mix
    if len(focus_before) >= MINIMUM_SAMPLE and len(focus_after) >= MINIMUM_SAMPLE:
        effects = {
            dimension: mix_decomposition(focus_before, focus_after, dimension, total)
            for dimension in MIX_DIMENSIONS if dimension not in filters
        }
        if effects:
            top = max(effects, key=lambda name: effects[name]["mix_effect"] * sign)
            change = facts.primary["absolute_change"] if facts.primary else 0.0
            facts.mix = {"dimension": top, **effects[top],
                         "share_of_change": effects[top]["mix_effect"] / change if change else 0.0}
            facts.add(
                "mix", "events", "mix_decomposition", "How much of the change comes from who visited",
                {**facts.mix, "by_dimension": effects},
                definition={**window_definition, "function": "Kitagawa rate/mix decomposition, one dimension at a time"},
            )

    # 6. Payment failures
    facts.payment_available = {"payment_initiated", "payment_failed"} <= event_names
    if facts.payment_available and steps != ["payment_initiated", "payment_failed"]:
        _, pay_before, pay_after = load_windows(
            db, steps=["payment_initiated", "payment_failed"], bounds=bounds, feature_keys=feature_keys, **scope)
        facts.payment = compare(pair(pay_before.select(in_focus), 2), pair(pay_after.select(in_focus), 2))
        if facts.payment:
            facts.add(
                "payment", "events", "payment_failure_rate", "Share of users starting payment who hit a failure",
                dict(facts.payment), definition={**window_definition, "steps": ["payment_initiated", "payment_failed"]},
            )

    # 7. Tracking health, on the whole product rather than the segment
    def per_day(window: Window, name: str) -> float:
        days = max((window.end_at - window.start_at).total_seconds() / 86400, 0.5)
        return sum(counts[name] for counts in window.daily_events.values()) / days

    silent = []
    day = boundary.date() + timedelta(days=1)
    while day < after_end.date():
        if not after.daily_events.get(day):
            silent.append(day.isoformat())
        day += timedelta(days=1)
    vanished = [name for name in steps if per_day(before, name) >= 1 and per_day(after, name) == 0]
    entry_before, entry_after = per_day(before, steps[0]), per_day(after, steps[0])
    facts.tracking = {
        "silent_days": silent, "vanished_events": vanished,
        "entries_per_day_before": round(entry_before, 1), "entries_per_day_after": round(entry_after, 1),
        "entry_volume_change": entry_after / entry_before - 1 if entry_before else None,
    }
    facts.add(
        "tracking", "events", "tracking_health", "Event tracking continuity", dict(facts.tracking),
        definition={"function": "daily event volume for each funnel step, whole product", "steps": steps,
                    "before": window_definition["before"], "after": window_definition["after"]},
        observed=bool(entry_before or entry_after),
    )
    if focus_after or focus_before:
        everyone = before.journeys + after.journeys
        facts.missing_dimension_share = max(
            (sum(1 for j in everyone if j.dimensions.get(name) is None) / len(everyone) for name in filters), default=0.0
        )

    # 8. Release content and competing changes
    stage_terms = set()
    stage = facts.worst_step
    if stage:
        stage_terms = set(tokens(step_label(stage["to_step"]) + " " + step_label(stage["from_step"]))) - set(
            tokens("started submitted initiated completed opened viewed"))
    if release is not None:
        features = db.scalars(
            select(ProductFeature).join(ReleaseFeature, ReleaseFeature.feature_id == ProductFeature.id)
            .where(ReleaseFeature.release_id == release.id).order_by(ProductFeature.key)
        ).all()
        pulls = db.scalars(
            select(PullRequest).join(ReleasePullRequest, ReleasePullRequest.pull_request_id == PullRequest.id)
            .where(ReleasePullRequest.release_id == release.id).order_by(PullRequest.number)
        ).all()
        relevant = [
            pull for pull in pulls if stage_terms & set(tokens(f"{pull.title} {pull.description} {' '.join(pull.labels)}"))
        ]
        relevant_features = [f for f in features if stage_terms & set(tokens(f"{f.key} {f.name} {f.area}"))]
        platform = {"Android": "android", "iOS": "ios", "iPadOS": "ios", "Windows": "web", "macOS": "web",
                    "Linux": "web"}.get(filters.get("operating_system", ""))
        # Platforms are optional in the catalog. Unrecorded is unknown, not "unaffected".
        recorded_platforms = [p.affected_platforms for p in (relevant or pulls) if p.affected_platforms]
        facts.release_context = {
            "release_name": release.name, "version": release.version,
            "features": [{"key": f.key, "name": f.name, "platforms": f.affected_platforms} for f in features],
            "pull_requests": [{"number": p.number, "title": p.title, "platforms": p.affected_platforms} for p in pulls],
            "related_to_step": sorted(stage_terms),
            "relevant_pull_requests": [p.number for p in relevant],
            "relevant_features": [f.key for f in relevant_features],
            "platform_touched": (
                any(platform in named for named in recorded_platforms) if platform and recorded_platforms else None),
        }
        facts.add(
            "release", "releases", "release_contents", f"What shipped in {release.name} ({release.version})",
            facts.release_context,
            definition={"function": "release feature and pull-request mappings", "release_id": release.id},
            references=[f"release:{release.id}", *(f"pull_request:{p.id}" for p in pulls)],
            observed=bool(features or pulls),
        )
    for item, other in production_deployments(db, start_at=before_start, end_at=after_end, **scope):
        if release is not None and other.id == release.id:
            continue
        at = as_utc(item.deployed_at)
        facts.other_deployments.append({
            "release_id": other.id, "release_name": other.name, "version": other.version, "deployed_at": at.isoformat(),
            "days_from_boundary": round((at - boundary).total_seconds() / 86400, 1), "deployment_id": item.id,
        })
    if facts.other_deployments:
        facts.add(
            "other_deployments", "releases", "other_deployments", "Other production deployments in the same period",
            {"deployments": facts.other_deployments},
            definition={"function": "production deployments", "from": before_start.isoformat(), "to": after_end.isoformat()},
            references=[f"deployment:{item['deployment_id']}" for item in facts.other_deployments],
        )

    # 9. Experiments running in the after window
    overlapping = db.scalars(
        select(Experiment).where(
            Experiment.workspace_id == workspace_id, Experiment.product_id == product_id,
            Experiment.status.in_([ExperimentStatus.running, ExperimentStatus.completed]),
            Experiment.start_at <= after_end,
            (Experiment.end_at.is_(None)) | (Experiment.end_at > boundary),
        ).order_by(Experiment.start_at)
    ).all()
    for experiment in overlapping:
        outcomes = {
            item.arm: item for item in db.scalars(select(ExperimentArmOutcome).where(
                ExperimentArmOutcome.experiment_id == experiment.id,
                ExperimentArmOutcome.metric == experiment.primary_metric))
        }
        control = outcomes.get(experiment.control_group)
        effects = []
        for arm in experiment.treatment_groups:
            treatment = outcomes.get(arm)
            if control and treatment:
                effects.append({"arm": arm, **compare(
                    (control.participants, control.conversions), (treatment.participants, treatment.conversions))})
        facts.experiments.append({
            "experiment_key": experiment.experiment_key, "name": experiment.name, "status": experiment.status.value,
            "primary_metric": experiment.primary_metric, "started_at": as_utc(experiment.start_at).isoformat(),
            "started_after_boundary": as_utc(experiment.start_at) >= boundary - timedelta(days=1), "effects": effects,
        })
    facts.add(
        "experiments", "experiments", "overlapping_experiments", "Experiments live after the change",
        {"experiments": facts.experiments, "count": len(facts.experiments)},
        definition={"function": "experiments overlapping the after window", "after": window_definition["after"]},
    )

    # 10. Customer feedback
    records = db.scalars(
        select(FeedbackRecord).where(
            FeedbackRecord.workspace_id == workspace_id, FeedbackRecord.product_id == product_id,
            FeedbackRecord.submitted_at >= before_start, FeedbackRecord.submitted_at <= after_end,
        ).order_by(FeedbackRecord.submitted_at.desc()).limit(5000)
    ).all()
    if records:
        terms = stage_terms or set(tokens(" ".join(step_label(name) for name in steps[-3:]))) - set(
            tokens("started submitted initiated completed opened viewed"))

        def on_topic(record: FeedbackRecord) -> bool:
            return bool(terms & set(tokens(f"{record.text} {record.feature_key or ''} {' '.join(record.topics)}")))

        split = {"before": [r for r in records if as_utc(r.submitted_at) < boundary],
                 "after": [r for r in records if as_utc(r.submitted_at) >= boundary]}
        negative = {
            name: [r for r in items if r.sentiment == "negative" and on_topic(r)] for name, items in split.items()
        }
        days = {"before": before_days, "after": max((after_end - boundary).total_seconds() / 86400, 0.5)}
        facts.feedback = {
            **{name: {"total_records": len(split[name]), "related_negative": len(negative[name]),
                      "related_negative_per_day": round(len(negative[name]) / days[name], 2),
                      "related_negative_share": len(negative[name]) / len(split[name]) if split[name] else None}
               for name in ("before", "after")},
            "topic_terms": sorted(terms),
            "p_value": (
                fisher_exact_p_value(len(split["before"]), len(negative["before"]), len(split["after"]), len(negative["after"]))
                if split["before"] and split["after"] else None),
        }
        facts.add(
            "feedback", "feedback", "related_negative_feedback", "Negative feedback about the affected step",
            facts.feedback,
            definition={"function": "negative feedback mentioning the affected step", "terms": sorted(terms),
                        "before": window_definition["before"], "after": window_definition["after"],
                        "note": "Feedback has no user-segment fields, so this covers all users."},
            references=[f"feedback_record:{r.id}" for r in negative["after"][:25]],
        )
        # On a tie-break of meaning, prefer negative feedback written after the change.
        index = HybridIndex([
            SearchDocument(r.id, r.text, as_utc(r.submitted_at),
                           {"sentiment": r.sentiment, "topic": r.primary_topic, "source": r.source, "synthetic": r.is_synthetic})
            for r in split["after"] if r.sentiment != "positive"
        ])
        query = question if not stage else f"{question} {step_label(stage['from_step'])} {step_label(stage['to_step'])}"
        for hit in index.search(query, limit=5):
            facts.citations.append({
                "reference_id": f"feedback_record:{hit.document.id}", "text": hit.passage[:600],
                "source": hit.document.metadata["source"], "submitted_at": hit.document.submitted_at,
                "sentiment": hit.document.metadata["sentiment"], "topic": hit.document.metadata["topic"],
                "score": hit.score, "is_synthetic": hit.document.metadata["synthetic"],
            })
    return facts
