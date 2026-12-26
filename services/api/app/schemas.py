import json
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Optional
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator, SecretStr

from app.models import WorkspaceRole


class WorkspaceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    slug: str


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    full_name: str
    is_active: bool
    created_at: datetime


class RegistrationRequest(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=200)
    password: str = Field(min_length=8, max_length=128)
    workspace_name: str = Field(default="ShopEase", min_length=2, max_length=200)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: Optional[str] = None
    csrf_token: Optional[str] = None
    token_type: str = "bearer"
    user: UserRead
    workspace: WorkspaceRead


class ProductCreate(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    slug: str = Field(min_length=2, max_length=100, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class ProductRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    workspace_id: str
    name: str
    slug: str
    created_at: datetime


SupportedInvestigationMetric = Literal[
    "event_count",
    "unique_users",
    "funnel_conversion",
    "segment_conversion",
    "cohort_retention",
    "anomaly_activity",
    "negative_feedback_volume",
    "release_impact",
    "experiment_uplift",
]
SupportedSegmentDimension = Literal[
    "device",
    "operating_system",
    "app_version",
    "country",
    "user_type",
    "acquisition_channel",
]
SupportedCohortDefinition = Literal["first_activity", "registration", "first_purchase"]


class InvestigationTimeRange(BaseModel):
    start_at: datetime
    end_at: datetime

    @field_validator("start_at", "end_at")
    @classmethod
    def require_aware_time_range(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Time range timestamps must include a timezone")
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def validate_order(self) -> "InvestigationTimeRange":
        if self.start_at > self.end_at:
            raise ValueError("start_at must be earlier than or equal to end_at")
        return self


class InvestigationSegmentIntent(BaseModel):
    dimension: SupportedSegmentDimension
    value: Optional[str] = Field(default=None, max_length=100)


class InvestigationHypothesis(BaseModel):
    hypothesis: str = Field(min_length=1, max_length=500)
    evidence_to_check: list[str] = Field(min_length=1, max_length=5)


class InvestigationQuestionRequest(BaseModel):
    product_id: str = Field(min_length=1, max_length=36)
    question: str = Field(min_length=5, max_length=2000)


class InvestigationQuestionIntent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    objective: str = Field(min_length=1, max_length=1000)
    product_area: Optional[str] = Field(default=None, max_length=100)
    metrics: list[SupportedInvestigationMetric] = Field(default_factory=list, max_length=5)
    time_range: Optional[InvestigationTimeRange] = None
    event_names: list[str] = Field(default_factory=list, max_length=10)
    funnel_steps: list[str] = Field(default_factory=list, max_length=10)
    segments: list[InvestigationSegmentIntent] = Field(default_factory=list, max_length=10)
    cohorts: list[SupportedCohortDefinition] = Field(default_factory=list, max_length=3)
    cohort_periods: int = Field(default=6, ge=1, le=12)
    feature_keys: list[str] = Field(default_factory=list, max_length=10)
    release_ids: list[str] = Field(default_factory=list, max_length=10)
    experiment_keys: list[str] = Field(default_factory=list, max_length=5)
    question_type: Literal["descriptive", "diagnostic"] = "descriptive"
    expected_direction: Optional[Literal["increase", "decrease"]] = None
    hypotheses: list[InvestigationHypothesis] = Field(default_factory=list, max_length=5)
    missing_information: list[str] = Field(default_factory=list, max_length=10)
    ambiguities: list[str] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def validate_event_selections(self) -> "InvestigationQuestionIntent":
        if len(set(self.event_names)) != len(self.event_names):
            raise ValueError("event_names must be unique")
        if len(set(self.funnel_steps)) != len(self.funnel_steps):
            raise ValueError("funnel_steps must be unique")
        return self


class InvestigationQuestionInterpretation(BaseModel):
    product_id: str
    product_name: str
    interpretation: InvestigationQuestionIntent
    evidence_retrieved: Literal[False] = False
    grounding_notice: str


class InvestigationRunRequest(BaseModel):
    product_id: str = Field(min_length=1, max_length=36)
    question: str = Field(min_length=5, max_length=2000)


class InvestigationUserInput(BaseModel):
    product_id: str
    question: str


class InvestigationEvidence(BaseModel):
    id: str = ""
    source: Literal["events", "feedback", "cohorts", "releases", "experiments"]
    metric: str
    label: str
    value: dict[str, Any]
    reference_ids: list[str] = Field(default_factory=list)
    status: Literal["observed", "insufficient_evidence"]
    classification: Literal["database_observation"] = "database_observation"
    definition: dict[str, Any] = Field(default_factory=dict)


class InvestigationStatisticalFinding(BaseModel):
    metric: str
    event_name: str
    day: datetime
    observed_value: float
    baseline_mean: float
    baseline_stddev: float
    z_score: Optional[float] = None
    direction: Literal["increase", "decrease"]
    classification: Literal["observed_statistical_anomaly"] = "observed_statistical_anomaly"
    confirmed_product_issue: Literal[False] = False


class HypothesisCheck(BaseModel):
    outcome: Literal["supports", "contradicts", "inconclusive"]
    statement: str
    evidence_ids: list[str] = Field(default_factory=list)


class HypothesisEvaluation(BaseModel):
    kind: str
    hypothesis: str
    origin: Literal["model", "system"]
    verdict: Literal["supported", "contradicted", "indeterminate"]
    strength: Literal["none", "weak", "moderate", "strong"]
    causal_status: Literal["association_only", "randomized_experiment"] = "association_only"
    checks: list[HypothesisCheck] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)


class SufficiencyCheck(BaseModel):
    name: str
    status: Literal["pass", "warn", "fail"]
    detail: str


class EvidenceSufficiency(BaseModel):
    level: Literal["sufficient", "limited", "insufficient"]
    checks: list[SufficiencyCheck] = Field(default_factory=list)


class InvestigationClaim(BaseModel):
    id: str
    text: str
    kind: Literal["observation", "statistical", "hypothesis"]
    evidence_ids: list[str]
    supported: bool


class InvestigationCitation(BaseModel):
    reference_id: str
    text: str
    source: str
    submitted_at: datetime
    sentiment: str
    topic: str
    score: float
    is_synthetic: bool = False


class InvestigationTraceStep(BaseModel):
    sequence: int
    node: str
    status: Literal["completed", "skipped", "looped", "failed"]
    detail: str
    duration_ms: float


class InvestigationRunResponse(BaseModel):
    id: Optional[str] = None
    created_at: Optional[datetime] = None
    interpreter: Optional[str] = None
    duration_ms: Optional[int] = None
    headline: Optional[str] = None
    hypotheses: list[HypothesisEvaluation] = Field(default_factory=list)
    sufficiency: Optional[EvidenceSufficiency] = None
    conflicts: list[str] = Field(default_factory=list)
    claims: list[InvestigationClaim] = Field(default_factory=list)
    citations: list[InvestigationCitation] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)
    trace: list[InvestigationTraceStep] = Field(default_factory=list)
    rating: Optional[str] = None
    note: Optional[str] = None
    status: Literal["completed", "clarification_required", "insufficient_evidence"]
    user_input: InvestigationUserInput
    interpretation: Optional[InvestigationQuestionIntent] = None
    period: Optional[InvestigationTimeRange] = None
    period_source: Optional[Literal["model_interpreted", "default_last_30_days"]] = None
    evidence: list[InvestigationEvidence] = Field(default_factory=list)
    statistical_findings: list[InvestigationStatisticalFinding] = Field(default_factory=list)
    clarification_questions: list[str] = Field(default_factory=list)
    hypothesis_evaluation: Literal["not_performed", "performed"] = "not_performed"
    limitations: list[str] = Field(default_factory=list)


class InvestigationSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    product_id: str
    question: str
    status: str
    headline: Optional[str]
    interpreter: str
    duration_ms: int
    rating: Optional[str]
    created_at: datetime


class InvestigationPage(BaseModel):
    items: list[InvestigationSummary]
    total: int
    limit: int
    offset: int


class InvestigationFeedback(BaseModel):
    rating: Optional[Literal["useful", "not_useful"]] = None
    note: Optional[str] = Field(default=None, max_length=2000)


class ProductEventCreate(BaseModel):
    event_id: Optional[str] = Field(default=None, min_length=1, max_length=128)
    product_id: str = Field(min_length=1, max_length=36)
    event_name: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z][A-Za-z0-9_.-]*$")
    event_timestamp: datetime
    user_id: Optional[str] = Field(default=None, min_length=1, max_length=128)
    anonymous_id: Optional[str] = Field(default=None, min_length=1, max_length=128)
    session_id: str = Field(min_length=1, max_length=128)
    device: Optional[str] = Field(default=None, max_length=80)
    operating_system: Optional[str] = Field(default=None, max_length=80)
    platform: Optional[str] = Field(default=None, max_length=80)
    app_version: Optional[str] = Field(default=None, max_length=80)
    country: Optional[str] = Field(default=None, min_length=2, max_length=2)
    user_type: Optional[str] = Field(default=None, max_length=80)
    acquisition_channel: Optional[str] = Field(default=None, max_length=100)
    properties: dict[str, Any] = Field(default_factory=dict)

    @field_validator("event_id", "user_id", "anonymous_id", "session_id")
    @classmethod
    def reject_blank_identifiers(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and not value.strip():
            raise ValueError("Identifier cannot be blank")
        return value

    @field_validator("event_timestamp")
    @classmethod
    def require_timezone_and_normalize_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("event_timestamp must include a timezone")
        value = value.astimezone(timezone.utc)
        if value > datetime.now(timezone.utc) + timedelta(minutes=5):
            raise ValueError("event_timestamp cannot be more than 5 minutes in the future")
        return value

    @field_validator("country")
    @classmethod
    def normalize_country_code(cls, value: Optional[str]) -> Optional[str]:
        return value.upper() if value is not None else None

    @field_validator("properties")
    @classmethod
    def bound_properties(cls, value: dict[str, Any]) -> dict[str, Any]:
        if len(value) > 100:
            raise ValueError("At most 100 custom properties are allowed")
        try:
            encoded = json.dumps(value, separators=(",", ":"), allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ValueError("Properties must contain valid JSON values") from exc
        if len(encoded.encode("utf-8")) > 32_768:
            raise ValueError("Custom properties must not exceed 32 KiB")
        return value

    @model_validator(mode="after")
    def require_user_or_anonymous_identifier(self) -> "ProductEventCreate":
        if not self.user_id and not self.anonymous_id:
            raise ValueError("Provide either user_id or anonymous_id")
        if self.event_id is None:
            self.event_id = str(uuid4())
        return self


class ProductEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    workspace_id: str
    product_id: str
    event_id: str
    event_name: str
    event_timestamp: datetime
    received_at: datetime
    user_id: Optional[str]
    anonymous_id: Optional[str]
    session_id: str
    device: Optional[str]
    operating_system: Optional[str]
    platform: Optional[str]
    app_version: Optional[str]
    country: Optional[str]
    user_type: Optional[str]
    acquisition_channel: Optional[str]
    properties: dict[str, Any]


class BatchProductEvents(BaseModel):
    events: list[Any] = Field(min_length=1, max_length=1000)


class EventIngestResult(BaseModel):
    input_count: int
    inserted_count: int
    duplicate_count: int


class ProductEventPage(BaseModel):
    items: list[ProductEventRead]
    total: int
    limit: int
    offset: int


class FunnelRequest(BaseModel):
    steps: list[str] = Field(min_length=2, max_length=10)
    start_at: datetime
    end_at: datetime
    product_id: Optional[str] = Field(default=None, min_length=1, max_length=36)

    @field_validator("steps")
    @classmethod
    def validate_steps(cls, steps: list[str]) -> list[str]:
        if any(not step or len(step) > 100 or not step[0].isalpha() for step in steps):
            raise ValueError("Funnel steps must be valid event names")
        if len(set(steps)) != len(steps):
            raise ValueError("Funnel steps must be unique")
        return steps

    @field_validator("start_at", "end_at")
    @classmethod
    def normalize_funnel_date(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Funnel dates must include a timezone")
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def validate_date_range(self) -> "FunnelRequest":
        if self.start_at > self.end_at:
            raise ValueError("start_at must not be after end_at")
        return self


class FunnelStepResult(BaseModel):
    event_name: str
    users: int
    conversion_from_previous: Optional[float]
    dropoff_users: Optional[int]
    dropoff_rate: Optional[float]


class FunnelResult(BaseModel):
    start_at: datetime
    end_at: datetime
    product_id: Optional[str]
    steps: list[FunnelStepResult]
    entered_users: int
    converted_users: int
    overall_conversion_rate: float


class TrendRequest(FunnelRequest):
    @model_validator(mode="after")
    def limit_trend_window(self) -> "TrendRequest":
        if (self.end_at.date() - self.start_at.date()).days > 30:
            raise ValueError("Trend windows are limited to 31 UTC calendar days")
        return self


class FunnelTrendPoint(BaseModel):
    day: datetime
    entered_users: int
    converted_users: int
    conversion_rate: float


class FunnelTrendResult(BaseModel):
    start_at: datetime
    end_at: datetime
    steps: list[str]
    points: list[FunnelTrendPoint]
    interpretation: str


class SegmentRequest(FunnelRequest):
    dimension: str = Field(
        pattern=r"^(device|operating_system|app_version|country|user_type|acquisition_channel)$"
    )


class FunnelSegmentResult(BaseModel):
    segment: str
    entered_users: int
    converted_users: int
    overall_conversion_rate: float
    steps: list[FunnelStepResult]


class SegmentAnalysis(BaseModel):
    dimension: str
    start_at: datetime
    end_at: datetime
    product_id: Optional[str]
    segments: list[FunnelSegmentResult]


class CohortRequest(BaseModel):
    start_at: datetime
    end_at: datetime
    product_id: Optional[str] = Field(default=None, min_length=1, max_length=36)
    cohort_periods: int = Field(default=6, ge=1, le=12)
    cohort_definition: str = Field(
        default="first_activity",
        pattern=r"^(first_activity|registration|first_purchase)$",
    )

    @field_validator("start_at", "end_at")
    @classmethod
    def normalize_cohort_date(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Cohort dates must include a timezone")
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def validate_date_range(self) -> "CohortRequest":
        if self.start_at > self.end_at:
            raise ValueError("start_at must not be after end_at")
        return self


class CohortPeriodResult(BaseModel):
    period_index: int
    active_users: int
    retention_rate: float
    complete: bool


class CohortRowResult(BaseModel):
    cohort_week: datetime
    users: int
    periods: list[CohortPeriodResult]


class CohortAnalysis(BaseModel):
    cohort_definition: str
    start_at: datetime
    end_at: datetime
    product_id: Optional[str]
    cohorts: list[CohortRowResult]


class AnomalyRequest(BaseModel):
    event_name: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=100,
        pattern=r"^[A-Za-z][A-Za-z0-9_.-]*$",
    )
    metric: str = Field(default="event_count", pattern=r"^(event_count|unique_users|funnel_conversion)$")
    steps: Optional[list[str]] = Field(default=None, min_length=2, max_length=10)
    start_at: datetime
    end_at: datetime
    product_id: Optional[str] = Field(default=None, min_length=1, max_length=36)
    rolling_window_days: int = Field(default=7, ge=3, le=90)
    minimum_baseline_periods: int = Field(default=5, ge=3, le=90)
    z_threshold: float = Field(default=3.0, ge=1.0, le=10.0)

    @field_validator("start_at", "end_at")
    @classmethod
    def normalize_anomaly_date(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Anomaly analysis dates must include a timezone")
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def validate_anomaly_range(self) -> "AnomalyRequest":
        if self.start_at > self.end_at:
            raise ValueError("start_at must not be after end_at")
        if self.minimum_baseline_periods > self.rolling_window_days:
            raise ValueError("minimum_baseline_periods cannot exceed rolling_window_days")
        if self.metric == "funnel_conversion":
            if not self.steps:
                raise ValueError("steps are required for funnel_conversion anomalies")
            if any(not step or len(step) > 100 or not step[0].isalpha() for step in self.steps):
                raise ValueError("Funnel steps must be valid event names")
            if len(set(self.steps)) != len(self.steps):
                raise ValueError("Funnel steps must be unique")
            if (self.end_at.date() - self.start_at.date()).days > 30:
                raise ValueError("Funnel conversion anomaly windows are limited to 31 UTC calendar days")
        elif self.event_name is None:
            raise ValueError("event_name is required for event-count anomaly metrics")
        return self


class AnomalyPoint(BaseModel):
    day: datetime
    value: Optional[float]
    baseline_mean: Optional[float]
    is_anomaly: bool


class ObservedAnomaly(BaseModel):
    day: datetime
    observed_value: float
    baseline_mean: float
    baseline_stddev: float
    z_score: Optional[float]
    direction: str
    classification: str = "observed_anomaly"
    confirmed_product_issue: bool = False


class AnomalyAnalysis(BaseModel):
    event_name: str
    metric: str
    steps: Optional[list[str]] = None
    start_at: datetime
    end_at: datetime
    rolling_window_days: int
    z_threshold: float
    points: list[AnomalyPoint]
    anomalies: list[ObservedAnomaly]
    interpretation: str


class ProductFeatureCreate(BaseModel):
    key: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    area: str = Field(min_length=1, max_length=100)
    owner: Optional[str] = Field(default=None, max_length=200)
    affected_platforms: list[str] = Field(default_factory=list, max_length=20)


class ProductFeatureRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    workspace_id: str
    product_id: str
    key: str
    name: str
    description: str
    area: str
    owner: Optional[str]
    affected_platforms: list[str]
    created_at: datetime


class PullRequestCreate(BaseModel):
    number: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=4000)
    status: str = Field(default="open", pattern=r"^(open|merged|closed)$")
    author: Optional[str] = Field(default=None, max_length=200)
    labels: list[str] = Field(default_factory=list, max_length=50)
    affected_platforms: list[str] = Field(default_factory=list, max_length=20)
    created_at: datetime
    merged_at: Optional[datetime] = None

    @field_validator("created_at", "merged_at")
    @classmethod
    def normalize_pr_time(cls, value: Optional[datetime]) -> Optional[datetime]:
        if value is not None:
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError("Timestamp must include a timezone")
            return value.astimezone(timezone.utc)
        return value


class PullRequestRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    workspace_id: str
    product_id: str
    number: int
    title: str
    description: str
    status: str
    author: Optional[str]
    labels: list[str]
    affected_platforms: list[str]
    created_at: datetime
    merged_at: Optional[datetime]


class ReleaseCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    version: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=4000)
    status: str = Field(default="planned", pattern=r"^(planned|in_progress|deployed|cancelled)$")
    released_at: datetime

    @field_validator("released_at")
    @classmethod
    def normalize_release_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("released_at must include a timezone")
        return value.astimezone(timezone.utc)


class ReleasePullRequestMap(BaseModel):
    pull_request_id: str = Field(min_length=1, max_length=36)


class PullRequestFeatureMap(BaseModel):
    feature_id: str = Field(min_length=1, max_length=36)
    affected_platforms: list[str] = Field(default_factory=list, max_length=20)


class ReleaseFeatureMap(BaseModel):
    feature_id: str = Field(min_length=1, max_length=36)
    affected_platforms: list[str] = Field(default_factory=list, max_length=20)
    change_summary: str = Field(default="", max_length=2000)


class DeploymentCreate(BaseModel):
    environment: str = Field(pattern=r"^(development|staging|production)$")
    status: str = Field(default="pending", pattern=r"^(pending|in_progress|succeeded|failed|rolled_back)$")
    deployed_at: datetime
    commit_sha: Optional[str] = Field(default=None, min_length=7, max_length=64)

    @field_validator("deployed_at")
    @classmethod
    def normalize_deployment_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("deployed_at must include a timezone")
        return value.astimezone(timezone.utc)


class DeploymentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    release_id: str
    environment: str
    status: str
    deployed_at: datetime
    commit_sha: Optional[str]
    created_at: datetime


class PullRequestReadWithMappings(PullRequestRead):
    features: list[ProductFeatureRead] = Field(default_factory=list)


class ReleaseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    workspace_id: str
    product_id: str
    name: str
    version: str
    description: str
    status: str
    released_at: datetime
    created_at: datetime


class ReleaseDetail(ReleaseRead):
    pull_requests: list[PullRequestRead] = Field(default_factory=list)
    features: list[ProductFeatureRead] = Field(default_factory=list)
    deployments: list[DeploymentRead] = Field(default_factory=list)


class ReleaseImpactRequest(BaseModel):
    steps: list[str] = Field(default_factory=lambda: ["app_opened", "checkout_started", "payment_completed"], min_length=2, max_length=10)
    window_days: int = Field(default=14, ge=1, le=90)
    end_at: Optional[datetime] = None
    segment_dimension: Optional[str] = Field(default=None, pattern=r"^(device|operating_system|app_version|country|user_type|acquisition_channel)$")

    @field_validator("end_at")
    @classmethod
    def normalize_impact_end(cls, value: Optional[datetime]) -> Optional[datetime]:
        if value is None:
            return value
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("end_at must include a timezone")
        return value.astimezone(timezone.utc)


class ReleaseImpactPeriod(BaseModel):
    start_at: datetime
    end_at: datetime
    entered_users: int
    converted_users: int
    conversion_rate: float


class ReleaseImpactResult(BaseModel):
    release_id: str
    release_name: str
    release_version: str
    deployment_environment: str
    deployment_at: datetime
    before: ReleaseImpactPeriod
    after: ReleaseImpactPeriod
    absolute_change: float
    relative_change: Optional[float]
    confidence_interval_95: Optional[dict[str, float]] = None
    p_value: Optional[float] = None
    statistically_significant: bool = False
    sample_size_adequacy: str = "insufficient_for_reliable_inference"
    related_pull_requests: list[PullRequestRead]
    related_features: list[ProductFeatureRead]
    segment_before: list[dict[str, Any]]
    segment_after: list[dict[str, Any]]
    evidence: str


class FeedbackCreate(BaseModel):
    feedback_id: str = Field(min_length=1, max_length=128)
    source: str = Field(min_length=1, max_length=50)
    text: str = Field(min_length=1, max_length=8000)
    submitted_at: datetime
    is_synthetic: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("submitted_at")
    @classmethod
    def normalize_feedback_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("submitted_at must include a timezone")
        return value.astimezone(timezone.utc)


class FeedbackBatchCreate(BaseModel):
    feedback: list[FeedbackCreate] = Field(min_length=1, max_length=500)


class FeedbackRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    workspace_id: str
    product_id: str
    feedback_id: str
    source: str
    text: str
    submitted_at: datetime
    is_synthetic: bool
    sentiment: str
    sentiment_confidence: float
    primary_topic: str
    topics: list[str]
    issue_category: str
    feature_key: Optional[str]
    feature_confidence: float
    processing_status: str
    processing_error: Optional[str]
    summary: Optional[str]
    metadata: dict[str, Any]
    created_at: datetime


class FeedbackIngestResult(BaseModel):
    input_count: int
    inserted_count: int
    duplicate_count: int


class FeedbackPage(BaseModel):
    items: list[FeedbackRead]
    total: int
    limit: int
    offset: int


class FeedbackClusterRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    workspace_id: str
    product_id: str
    title: str
    description: str
    primary_topic: str
    dominant_sentiment: str
    feedback_count: int
    representative_feedback: list[str]
    first_seen_at: datetime
    latest_at: datetime


class ExperimentCreate(BaseModel):
    experiment_key: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=200)
    hypothesis: str = Field(min_length=1, max_length=2000)
    description: str = Field(default="", max_length=4000)
    start_at: datetime
    end_at: Optional[datetime] = None
    control_group: str = Field(min_length=1, max_length=100)
    treatment_groups: list[str] = Field(min_length=1, max_length=20)
    primary_metric: str = Field(min_length=1, max_length=100)
    secondary_metrics: list[str] = Field(default_factory=list, max_length=20)
    assignment: dict[str, Any] = Field(default_factory=dict)
    status: str = Field(default="running", pattern=r"^(draft|running|completed|cancelled)$")

    @field_validator("start_at", "end_at")
    @classmethod
    def normalize_experiment_time(cls, value: Optional[datetime]) -> Optional[datetime]:
        if value is None:
            return value
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Timestamp must include a timezone")
        return value.astimezone(timezone.utc)


class ExperimentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    workspace_id: str
    product_id: str
    experiment_key: str
    name: str
    hypothesis: str
    description: str
    start_at: datetime
    end_at: Optional[datetime]
    control_group: str
    treatment_groups: list[str]
    primary_metric: str
    secondary_metrics: list[str]
    assignment: dict[str, Any]
    status: str
    created_at: datetime


class ExperimentAnalysisRequest(BaseModel):
    control_count: int = Field(ge=1)
    control_conversions: int = Field(ge=0)
    treatment_count: int = Field(ge=1)
    treatment_conversions: int = Field(ge=0)

    @model_validator(mode="after")
    def validate_conversions(self) -> "ExperimentAnalysisRequest":
        if self.control_conversions > self.control_count:
            raise ValueError("control_conversions cannot exceed control_count")
        if self.treatment_conversions > self.treatment_count:
            raise ValueError("treatment_conversions cannot exceed treatment_count")
        return self


class ExperimentArmOutcomeWrite(BaseModel):
    arm: str = Field(min_length=1, max_length=100)
    participants: int = Field(ge=1, le=2_000_000_000)
    conversions: int = Field(ge=0)

    @model_validator(mode="after")
    def validate_conversions(self) -> "ExperimentArmOutcomeWrite":
        if self.conversions > self.participants:
            raise ValueError("conversions cannot exceed participants")
        return self


class ExperimentOutcomesWrite(BaseModel):
    metric: Optional[str] = Field(default=None, min_length=1, max_length=100)
    arms: list[ExperimentArmOutcomeWrite] = Field(min_length=1, max_length=21)
    is_synthetic: bool = False

    @model_validator(mode="after")
    def unique_arms(self) -> "ExperimentOutcomesWrite":
        if len({item.arm for item in self.arms}) != len(self.arms):
            raise ValueError("Each arm may appear only once")
        return self


class ExperimentOutcomesFromEvents(BaseModel):
    exposure_event: str = Field(default="experiment_exposed", min_length=1, max_length=100)
    conversion_event: str = Field(min_length=1, max_length=100)
    metric: Optional[str] = Field(default=None, min_length=1, max_length=100)


class ExperimentArmOutcomeRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    arm: str
    metric: str
    participants: int
    conversions: int
    source: str
    is_synthetic: bool
    recorded_at: datetime


class ExperimentComparison(BaseModel):
    arm: str
    participants: int
    conversions: int
    treatment_rate: float
    absolute_uplift: float
    relative_uplift: Optional[float]
    confidence_interval_95: dict[str, float]
    bootstrap_interval_95: dict[str, float]
    p_value: float
    adjusted_p_value: float
    fisher_p_value: float
    primary_test: Literal["two_proportion_z", "fisher_exact"]
    statistically_significant: bool
    sample_size_adequacy: str
    required_sample_per_arm: Optional[int]


class ExperimentReport(BaseModel):
    experiment_id: str
    metric: str
    control_arm: str
    control_participants: int
    control_conversions: int
    control_rate: float
    comparisons: list[ExperimentComparison]
    overall_chi_square: dict[str, Any]
    sample_ratio_mismatch: dict[str, Any]
    correction: str
    verdict: Literal["improved", "regressed", "inconclusive"]
    randomized: bool
    is_synthetic: bool
    interpretation: str


class ExperimentAnalysis(BaseModel):
    experiment_id: str
    control_rate: float
    treatment_rate: float
    absolute_uplift: float
    relative_uplift: Optional[float]
    confidence_interval_95: dict[str, float]
    p_value: Optional[float]
    statistically_significant: bool
    sample_size_adequacy: str
    interpretation: str


class CommitCreate(BaseModel):
    sha: str = Field(min_length=7, max_length=64)
    message: str = Field(min_length=1, max_length=1000)
    author: Optional[str] = Field(default=None, max_length=200)
    committed_at: datetime

    @field_validator("committed_at")
    @classmethod
    def normalize_commit_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("committed_at must include a timezone")
        return value.astimezone(timezone.utc)


class CommitRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    workspace_id: str
    product_id: str
    sha: str
    message: str
    author: Optional[str]
    committed_at: datetime


class PullRequestCommitMap(BaseModel):
    commit_id: str = Field(min_length=1, max_length=36)


class FeedbackSearchHit(BaseModel):
    score: float
    passage: str
    matched_words: bool
    matched_meaning: bool
    feedback: FeedbackRead


class ApiKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class ApiKeyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    prefix: str
    created_at: datetime
    last_used_at: Optional[datetime]
    revoked_at: Optional[datetime]


class ApiKeyCreated(ApiKeyRead):
    key: str


class AuditEntry(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    action: str
    detail: dict[str, Any]
    user_id: Optional[str]
    created_at: datetime


class CsvImport(BaseModel):
    kind: Literal["events", "feedback"]
    content: str = Field(min_length=1, max_length=8_000_000)


class CsvImportResult(BaseModel):
    rows: int
    inserted: int
    duplicates: int
    rejected: int
    errors: list[str]


class GitHubSyncRequest(BaseModel):
    repository: str = Field(max_length=200, pattern=r"^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$")
    token: Optional[SecretStr] = None


class GitHubSyncResult(BaseModel):
    releases_added: int
    pull_requests_added: int
    note: str


class DemoResult(BaseModel):
    product_id: str
    counts: dict[str, int]
