from collections import Counter, defaultdict
from datetime import datetime
from typing import Iterable


TOPIC_TERMS = {
    "payments": ("payment", "charge", "charged", "card", "refund"),
    "checkout": ("checkout", "cart", "address"),
    "search": ("search", "ranking", "filter", "find"),
    "onboarding": ("onboarding", "signup", "sign up", "first use", "welcome"),
    "navigation": ("navigation", "menu", "button", "screen"),
    "performance": ("slow", "freeze", "freezes", "crash", "hang", "loading"),
    "pricing": ("price", "pricing", "cost", "expensive"),
    "account": ("account", "login", "password", "profile"),
    "notifications": ("notification", "alert", "email"),
}


def process_feedback_text(text: str) -> dict:
    lowered = text.lower()
    negative_terms = ("bad", "broken", "fail", "failed", "freeze", "freezes", "slow", "crash", "problem", "issue", "complaint", "cannot", "can't", "error",
                      "stuck", "won't", "doesn't", "not working", "confusing", "annoying", "frustrat", "gave up", "disappear")
    positive_terms = ("great", "good", "love", "easy", "fast", "fixed", "excellent", "helpful")
    negative_hits = sum(lowered.count(term) for term in negative_terms)
    positive_hits = sum(lowered.count(term) for term in positive_terms)
    if negative_hits > positive_hits:
        sentiment = "negative"
        confidence = min(0.99, 0.55 + 0.08 * negative_hits)
    elif positive_hits > negative_hits:
        sentiment = "positive"
        confidence = min(0.99, 0.55 + 0.08 * positive_hits)
    else:
        sentiment = "neutral"
        confidence = 0.55

    topics = [topic for topic, terms in TOPIC_TERMS.items() if any(term in lowered for term in terms)]
    if not topics:
        topics = ["general"]
    primary_topic = topics[0]
    if any(term in lowered for term in ("bug", "broken", "crash", "fail", "failed", "error", "freeze")):
        category = "bug_report"
    elif any(term in lowered for term in ("slow", "loading", "performance")):
        category = "performance_issue"
    elif any(term in lowered for term in ("wish", "should", "feature", "request")):
        category = "feature_request"
    elif "payment" in lowered or "charge" in lowered:
        category = "payment_issue"
    elif positive_hits:
        category = "positive_feedback"
    else:
        category = "usability_complaint"

    feature_key = (
        "payment" if "payments" in topics
        else "checkout" if "checkout" in topics
        else "search" if "search" in topics
        else "onboarding" if "onboarding" in topics
        else None
    )
    words = text.strip().split()
    summary = " ".join(words[:24]) + ("..." if len(words) > 24 else "")
    return {
        "sentiment": sentiment,
        "sentiment_confidence": confidence,
        "topics": topics,
        "primary_topic": primary_topic,
        "issue_category": category,
        "feature_key": feature_key,
        "feature_confidence": 0.8 if feature_key else 0.0,
        "summary": summary,
    }


def aggregate_feedback_clusters(records: Iterable[dict]) -> list[dict]:
    grouped = defaultdict(list)
    for record in records:
        grouped[record["primary_topic"]].append(record)
    clusters = []
    for topic, items in grouped.items():
        sentiments = Counter(item["sentiment"] for item in items)
        dominant = sentiments.most_common(1)[0][0]
        timestamps = [item["submitted_at"] for item in items]
        clusters.append({
            "title": f"{topic.replace('_', ' ').title()} feedback cluster",
            "description": f"Recurring {topic} feedback grouped deterministically by topic terms.",
            "primary_topic": topic,
            "dominant_sentiment": dominant,
            "feedback_count": len(items),
            "representative_feedback": [item["text"] for item in sorted(items, key=lambda value: value["submitted_at"], reverse=True)[:3]],
            "first_seen_at": min(timestamps),
            "latest_at": max(timestamps),
        })
    return sorted(clusters, key=lambda item: (-item["feedback_count"], item["primary_topic"]))
