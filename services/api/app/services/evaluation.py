"""Labelled ShopEase evaluation: does the investigator reach the known answer?

Labels describe what demo_data.py planted. The investigator never sees them.
"""

import time
from dataclasses import dataclass, field
from statistics import median
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import FeedbackRecord, Release
from app.schemas import InvestigationQuestionIntent, InvestigationRunResponse
from app.services.demo_data import FEEDBACK
from app.services.diagnostics import as_utc
from app.services.semantic_search import HybridIndex, SearchDocument


@dataclass
class Case:
    question: str
    metrics: set[str]
    segments: dict[str, Optional[str]] = field(default_factory=dict)
    release: Optional[str] = None
    experiment: Optional[str] = None
    status: str = "completed"
    headline: tuple[str, ...] = ()  # words the answer must contain
    absent: tuple[str, ...] = ()
    verdicts: dict[str, str] = field(default_factory=dict)


ANDROID_NEW = {"operating_system": "Android", "user_type": "new"}
CASES = [
    Case("Why did checkout conversion decrease among first-time Android users after the latest release?", {"release_impact"}, ANDROID_NEW,
         "2.9.0", headline=("fell", "2.9.0"), verdicts={"release_change": "supported", "funnel_step": "supported", "payment_failures": "contradicted",
                                                            "tracking_gap": "contradicted", "existing_trend": "contradicted"}),
    Case("What caused the drop in purchases by new Android customers since 2.9.0?", {"release_impact"}, ANDROID_NEW, "2.9.0",
         headline=("fell",), verdicts={"release_change": "supported", "funnel_step": "supported"}),
    Case("Why did checkout conversion drop for iOS users after the latest release?", {"release_impact"}, {"operating_system": "iOS"}, "2.9.0",
         absent=("fell",), verdicts={"release_change": "contradicted"}),
    Case("Did release 2.8.1 hurt checkout conversion?", {"release_impact"}, {}, "2.8.1", absent=("conversion for all users fell",)),
    Case("Did a deployment coincide with the increase in payment failures?", {"anomaly_activity"}, headline=("payment failed", "high", "2.8.2")),
    Case("Were there any unusual spikes in payment failures?", {"anomaly_activity"}, headline=("high",)),
    Case("Is the retention decline concentrated in a particular channel or app version?", {"cohort_retention"},
         {"acquisition_channel": None, "app_version": None}, headline=("paid search", "fell")),
    Case("Which acquisition channel has the worst retention?", {"cohort_retention"}, {"acquisition_channel": None}, headline=("paid search",)),
    Case("Did the new search experience improve purchase completion?", {"experiment_uplift"}, experiment="search-ranking", headline=("improved",)),
    Case("Did the cart reminder banner experiment increase checkout conversion?", {"experiment_uplift"}, experiment="cart-reminder",
         headline=("did not clearly change",)),
    Case("Did the guest checkout prompt experiment help?", {"experiment_uplift"}, experiment="guest-checkout-prompt", headline=("worsened",)),
    Case("Has the gift wrap offer experiment worked?", {"experiment_uplift"}, experiment="gift-wrap", headline=("did not clearly change",)),
    Case("Which product areas have the most negative feedback?", {"negative_feedback_volume"}, headline=("address",)),
    Case("What are customers complaining about?", {"negative_feedback_volume"}, headline=("address",)),
    Case("Are first-time Android users abandoning onboarding more than returning users?", {"segment_conversion"},
         {"operating_system": "Android", "user_type": None}, headline=("lowest for first-time",)),
    Case("Compare checkout conversion by operating system", {"segment_conversion"}, {"operating_system": None}),
    Case("What is our checkout conversion?", {"funnel_conversion"}, headline=("checkout conversion",)),
    Case("How many users completed a purchase last week?", {"unique_users"}),
    Case("How many searches were there in the last 14 days?", {"event_count"}, headline=("search",)),
    Case("What is the weather like?", set(), status="clarification_required"),
    Case("Did release 7.4.2 break checkout?", {"release_impact", "funnel_conversion"}, status="clarification_required"),
    Case("Why are Android users complaining?", {"negative_feedback_volume"}, status="clarification_required"),
]
# Paraphrases that share few or no words with the feedback they should find.
SEARCHES = [
    ("can't complete delivery details", "address"),
    ("form rejects my street", "address"),
    ("money taken but order not confirmed", "payment"),
    ("credit card rejected", "payment"),
    ("results are in a bad order when I look for items", "search"),
    ("registration process", "onboarding"),
    ("photos of items look nice", "catalog"),
]


def _intent_matches(case: Case, intent: Optional[InvestigationQuestionIntent], releases: dict[str, str]) -> bool:
    if intent is None:
        return not case.metrics
    if case.status == "clarification_required":
        return not case.metrics or set(intent.metrics) <= case.metrics
    return (
        set(intent.metrics) == case.metrics
        and {item.dimension: item.value for item in intent.segments} == case.segments
        and [releases.get(item) for item in intent.release_ids] == ([case.release] if case.release else [])
        and intent.experiment_keys == ([case.experiment] if case.experiment else [])
    )


def _answer_matches(case: Case, response: InvestigationRunResponse) -> bool:
    text = (response.headline or "").lower()
    return (response.status == case.status and all(word.lower() in text for word in case.headline)
            and not any(word.lower() in text for word in case.absent))


def score_cases(db: Session, product_id: str, workspace_id: str, investigate) -> dict[str, Any]:
    """`investigate(question)` returns (intent or None, response)."""
    releases = {item.id: item.version for item in db.scalars(select(Release).where(Release.product_id == product_id))}
    rows, latencies = [], []
    verdicts = verdicts_right = numeric_claims = unsupported = cited = claims = 0
    for case in CASES:
        began = time.perf_counter()
        intent, response = investigate(case.question)
        latencies.append((time.perf_counter() - began) * 1000)
        found = {item.kind: item.verdict for item in response.hypotheses}
        wrong = [f"{kind}: expected {want}, got {found.get(kind, 'missing')}" for kind, want in case.verdicts.items() if found.get(kind) != want]
        verdicts += len(case.verdicts)
        verdicts_right += len(case.verdicts) - len(wrong)
        known = {item.id for item in response.evidence}
        claims += len(response.claims)
        cited += sum(bool(claim.evidence_ids) and set(claim.evidence_ids) <= known for claim in response.claims)
        numeric_claims += len(response.claims)
        unsupported += sum(not claim.supported for claim in response.claims)
        if response.status == "completed" and not response.claims:
            unsupported += 1  # An answer without a checked claim counts against the system.
            numeric_claims += 1
        rows.append({
            "question": case.question, "intent_correct": _intent_matches(case, intent, releases), "answer_correct": _answer_matches(case, response),
            "hypotheses_wrong": wrong, "headline": response.headline, "latency_ms": round(latencies[-1], 1),
        })

    records = db.scalars(select(FeedbackRecord).where(FeedbackRecord.workspace_id == workspace_id, FeedbackRecord.product_id == product_id)).all()
    theme_of = {text: theme for theme, texts in FEEDBACK.items() for text in texts}
    # Repeated texts would inflate the score, so each distinct text is indexed once.
    distinct = list({record.text: record for record in records if record.text in theme_of}.values())
    index = HybridIndex([SearchDocument(id=r.id, text=r.text, submitted_at=as_utc(r.submitted_at)) for r in distinct])
    searches = []
    for query, theme in SEARCHES:
        hits = [theme_of[hit.document.text] for hit in index.search(query, limit=5)]
        rank = hits.index(theme) + 1 if theme in hits else None
        searches.append({"query": query, "expected": theme, "found": hits, "first_relevant_rank": rank})
    ordered = sorted(latencies)
    return {
        "cases": rows, "searches": searches,
        "summary": {
            "questions": len(rows),
            "intent_accuracy": sum(row["intent_correct"] for row in rows) / len(rows),
            "answer_accuracy": sum(row["answer_correct"] for row in rows) / len(rows),
            "hypothesis_accuracy": verdicts_right / verdicts if verdicts else None,
            "citation_coverage": cited / claims if claims else None,
            "unsupported_claim_rate": unsupported / numeric_claims if numeric_claims else 0.0,
            "retrieval_hit_rate_at_3": sum(bool(s["first_relevant_rank"]) and s["first_relevant_rank"] <= 3 for s in searches) / len(searches),
            "retrieval_mrr": sum(1 / s["first_relevant_rank"] if s["first_relevant_rank"] else 0 for s in searches) / len(searches),
            "median_latency_ms": round(median(latencies), 1),
            "p95_latency_ms": round(ordered[max(0, int(len(ordered) * 0.95) - 1)], 1),
        },
    }
