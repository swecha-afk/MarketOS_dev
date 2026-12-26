"""Rule-based question interpreter that needs no external provider.

It proposes the same JSON contract the LLM does, so its output passes through exactly the
same schema and catalog validation. When a question can't be mapped it leaves the metric
empty and says what is missing instead of guessing.
"""

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

INTERPRETER_NAME = "marketos-rules-v1"

FUNNELS = {
    "checkout": ["app_opened", "product_viewed", "add_to_cart", "checkout_started", "address_submitted",
                 "payment_initiated", "payment_completed"],
    "payment_failure": ["payment_initiated", "payment_failed"],
    "payment": ["payment_initiated", "payment_completed"],
    "onboarding": ["onboarding_started", "onboarding_completed"],
    "search": ["search_performed", "product_viewed", "payment_completed"],
}
COUNTRIES = {
    "united states": "US", "usa": "US", "america": "US", "united kingdom": "GB", "uk": "GB", "britain": "GB",
    "canada": "CA", "australia": "AU", "india": "IN", "indian": "IN", "germany": "DE", "german": "DE",
}
SEGMENT_VALUES = [
    (r"\bandroid\b", "operating_system", "Android"),
    (r"\b(ios|iphone)\b", "operating_system", "iOS"),
    (r"\bipad(os)?\b", "operating_system", "iPadOS"),
    (r"\bwindows\b", "operating_system", "Windows"),
    (r"\bmac(os)?\b", "operating_system", "macOS"),
    (r"\blinux\b", "operating_system", "Linux"),
    (r"\b(first[- ]time|new) (\w+ ){0,2}?(users?|customers?|shoppers?|buyers?|visitors?)\b", "user_type", "new"),
    (r"\b(returning|existing|repeat) (\w+ ){0,2}?(users?|customers?|shoppers?|buyers?|visitors?)\b", "user_type", "returning"),
    (r"\b(on )?desktop\b", "device", "desktop"),
    (r"\bmobile\b", "device", "mobile"),
    (r"\btablets?\b", "device", "tablet"),
    (r"\bpaid[- ]search\b", "acquisition_channel", "paid_search"),
    (r"\borganic\b", "acquisition_channel", "organic"),
    (r"\bsocial\b", "acquisition_channel", "social"),
    (r"\breferrals?\b", "acquisition_channel", "referral"),
    (r"\bemail (campaigns?|channel|traffic|users?)\b", "acquisition_channel", "email"),
]
BREAKDOWNS = [
    (r"\b(acquisition )?channels?\b", "acquisition_channel"),
    (r"\b(app )?versions?\b", "app_version"),
    (r"\b(operating systems?|platforms?|os)\b", "operating_system"),
    (r"\bdevices?\b", "device"),
    (r"\b(countr(y|ies)|regions?|markets?)\b", "country"),
    (r"\buser types?\b", "user_type"),
]
DECREASE = r"\b(decreas\w*|declin\w*|drop\w*|fall\w*|fell|down|reduc\w*|wors\w*|los\w*|lower|abandon\w*|regress\w*|hurt)\b"
INCREASE = r"\b(increas\w*|ris\w+|rose|grew|grow\w*|up|improv\w*|higher|spik\w*|surg\w*|jump\w*|better)\b"
DIAGNOSTIC = r"\b(why|cause\w*|explain\w*|reason\w*|root|hypothes\w*|what (happened|changed|went wrong)|investigate|coincid\w*|driv(e|es|ing|en))\b"
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]
STOP_WORDS = {"the", "new", "a", "an", "experience", "experiment", "test", "flow", "app", "shopease", "of", "and"}


def _time_range(text: str, now: datetime) -> Optional[dict[str, str]]:
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start: Optional[datetime] = None
    end = now
    match = re.search(r"\b(?:last|past|previous) (\d{1,3}) (day|week|month)s?\b", text)
    if match:
        start = now - timedelta(days=int(match[1]) * {"day": 1, "week": 7, "month": 30}[match[2]])
    elif re.search(r"\b(last|past|previous) week\b", text):
        start = now - timedelta(days=7)
    elif re.search(r"\b(last|past|previous) (month|30 days)\b", text):
        start = now - timedelta(days=30)
    elif re.search(r"\b(last|past|previous) quarter\b", text):
        start = now - timedelta(days=90)
    elif "yesterday" in text:
        start, end = midnight - timedelta(days=1), midnight - timedelta(microseconds=1)
    elif re.search(r"\btoday\b", text):
        start = midnight
    elif "this week" in text:
        start = midnight - timedelta(days=midnight.weekday())
    elif "this month" in text:
        start = midnight.replace(day=1)
    else:
        iso = re.findall(r"\b(\d{4}-\d{2}-\d{2})\b", text)
        try:
            days = [datetime.fromisoformat(item).replace(tzinfo=timezone.utc) for item in iso[:2]]
        except ValueError:
            days = []
        if len(days) == 2:
            start, end = min(days), max(days) + timedelta(days=1, microseconds=-1)
        elif len(days) == 1 and re.search(r"\bsince\b", text):
            start = days[0]
        elif len(days) == 1:
            start, end = days[0], days[0] + timedelta(days=1, microseconds=-1)
        else:
            for number, name in enumerate(MONTHS, start=1):
                if re.search(rf"\b(in|during|since|for) {name}\b", text):
                    year = now.year if number <= now.month else now.year - 1
                    start = datetime(year, number, 1, tzinfo=timezone.utc)
                    if not re.search(rf"\bsince {name}\b", text):
                        following = datetime(year + number // 12, number % 12 + 1, 1, tzinfo=timezone.utc)
                        end = min(now, following - timedelta(microseconds=1))
                    break
    if start is None or start > end:
        return None
    return {"start_at": start.isoformat(), "end_at": end.isoformat()}


def _find_releases(text: str, releases: list[dict]) -> tuple[list[str], list[str]]:
    versions = re.findall(r"\bv?(\d+\.\d+(?:\.\d+)?)\b", text)
    matched = [
        item["id"] for item in releases
        if item["version"].lstrip("v") in versions or item["name"].lower() in text
    ]
    if matched:
        return matched[:3], []
    if versions and re.search(r"\b(release|deploy\w*|version)\b", text):
        return [], [f"Release {versions[0]} is not in this product's release catalog. Which release should be used?"]
    if re.search(r"\b(release|deploy\w*|rollout|launch|update|ship\w*)\b", text):
        deployed = [item for item in releases if item.get("deployed", True)]
        if deployed:
            return [deployed[0]["id"]], []
        return [], ["No deployed release is recorded for this product. Which change should be compared?"]
    return [], []


def _find_experiment(text: str, experiments: list[dict]) -> Optional[str]:
    words = set(re.findall(r"[a-z]+", text))
    best, best_score = None, 0
    for item in experiments:
        terms = set(re.findall(r"[a-z]+", f"{item['key']} {item['name']}".lower())) - STOP_WORDS
        score = len(terms & words)
        if item["key"].lower() in text or item["name"].lower() in text:
            score += 5
        if score > best_score:
            best, best_score = item["key"], score
    return best


def interpret_locally(question: str, context: dict[str, Any]) -> dict[str, Any]:
    text = " ".join(question.lower().replace("’", "'").split())
    events = set(context["allowed_event_names"])
    now = datetime.fromisoformat(context["current_utc_time"])
    time_range = _time_range(text, now)
    diagnostic = bool(re.search(DIAGNOSTIC, text))
    decreasing, increasing = re.search(DECREASE, text), re.search(INCREASE, text)
    direction = None
    if decreasing or increasing:
        direction = "decrease" if decreasing and not (increasing and increasing.start() < decreasing.start()) else "increase"

    filters: dict[str, set[str]] = {}
    for pattern, dimension, value in SEGMENT_VALUES:
        if re.search(pattern, text):
            filters.setdefault(dimension, set()).add(value)
    for name, code in COUNTRIES.items():
        if re.search(rf"\b{name}\b", text):
            filters.setdefault("country", set()).add(code)
    breakdowns = {dimension for dimension, values in filters.items() if len(values) > 1}
    breakdown_requested = re.search(
        r"\b(which|by|across|per|each|between|compare|particular|specific|segment\w*|concentrated|breakdown)\b", text
    )
    if breakdown_requested:
        breakdowns |= {
            dimension for pattern, dimension in BREAKDOWNS
            if re.search(pattern, text) and dimension not in filters
        }
    segments = [
        {"dimension": dimension, "value": next(iter(values))}
        for dimension, values in sorted(filters.items()) if dimension not in breakdowns
    ]
    ordered_breakdowns = sorted(breakdowns)
    retention = re.search(r"\b(retention|retain\w*|churn\w*|come back|coming back)\b", text)
    # Retention can be measured separately for each dimension; other metrics take one at a time.
    segments += [{"dimension": name, "value": None} for name in ordered_breakdowns[: 3 if retention else 1]]

    missing: list[str] = []
    intent: dict[str, Any] = {
        "objective": question.strip()[:900],
        "product_area": None,
        "metrics": [],
        "time_range": time_range,
        "event_names": [],
        "funnel_steps": [],
        "segments": segments,
        "cohorts": [],
        "cohort_periods": 6,
        "feature_keys": [],
        "release_ids": [],
        "experiment_keys": [],
        "question_type": "diagnostic" if diagnostic else "descriptive",
        "expected_direction": direction,
        "hypotheses": [],
        "missing_information": missing,
        "ambiguities": [],
    }

    def available(name: str) -> list[str]:
        steps = [step for step in FUNNELS[name] if step in events]
        return steps if len(steps) >= 2 and FUNNELS[name][-1] in steps else []

    def use_funnel(name: str) -> bool:
        intent["funnel_steps"] = available(name)
        if not intent["funnel_steps"]:
            missing.append(
                f"The events needed for the {name.replace('_', ' ')} funnel ({' → '.join(FUNNELS[name])}) "
                "are not recorded for this product. Which recorded events should define it?"
            )
        return bool(intent["funnel_steps"])

    feedback_question = re.search(
        r"\b(feedback|complain\w*|complaints?|reviews?|saying|sentiment|customer voice|support tickets?|unhappy)\b", text
    )
    experiments = context.get("allowed_experiments", [])
    experiment_key = _find_experiment(text, experiments) if experiments else None
    asks_experiment = re.search(r"\b(experiment|a/b|ab test|variant|treatment|uplift)\b", text) or (
        re.search(r"^(did|does|has|is) .*\b(improve|help|increase|lift|work|better)\w*\b", text)
        and not re.search(r"\b(release|deploy\w*)\b", text)
    )
    release_ids, release_questions = _find_releases(text, context["allowed_releases"])

    if feedback_question and not re.search(r"\b(conversion|checkout rate|retention)\b", text):
        intent["metrics"] = ["negative_feedback_volume"]
        intent["segments"] = []
        intent["question_type"] = "descriptive"
        if segments:
            missing.append(
                "Feedback records don't carry the requested user segment. Ask about feedback by product area "
                "instead, or remove the segment."
            )
        for feature in context["allowed_features"]:
            if re.search(rf"\b{re.escape(feature['name'].lower())}\b", text) and not re.search(r"\bwhich\b", text):
                intent["feature_keys"] = [feature["key"]]
                break
    elif asks_experiment and experiment_key:
        intent["metrics"] = ["experiment_uplift"]
        intent["experiment_keys"] = [experiment_key]
        intent["question_type"] = "descriptive"
        intent["segments"] = []
        if segments:
            missing.append("Experiment outcomes are stored per arm, not per user segment. Remove the segment to continue.")
    elif retention:
        intent["metrics"] = ["cohort_retention"]
        intent["cohorts"] = [
            "registration" if re.search(r"\bregist\w*|sign[- ]?ups?\b", text)
            else "first_purchase" if re.search(r"\bpurchas\w*|buyers?\b", text)
            else "first_activity"
        ]
        intent["question_type"] = "descriptive"
        if time_range is None:
            intent["time_range"] = {"start_at": (now - timedelta(days=60)).isoformat(), "end_at": now.isoformat()}
    elif re.search(r"\b(anomal\w*|unusual|spik\w*|outlier)\b", text) and not re.search(r"\bconversion\b|hypothes", text):
        named = [name for name in sorted(events) if name in text or name.replace("_", " ") in text]
        if not named and re.search(r"payment.{0,12}(fail|error)", text) and "payment_failed" in events:
            named = ["payment_failed"]
        intent["metrics"] = ["anomaly_activity"]
        intent["event_names"] = named[:1]
        intent["question_type"] = "descriptive"
        if not named:
            missing.append("Which recorded event should be checked for anomalies?")
    elif (
        re.search(r"payment.{0,14}(fail\w*|error\w*|declin\w*)", text) and "payment_failed" in events
        and re.search(r"\b(did|does|which|any|was|were)\b.*\b(deploy\w*|release)\b.*\bcoincid\w*|\bcoincid\w*", text)
        and not re.search(r"\b(latest|last|newest|recent) (release|deploy\w*)|\d+\.\d+", text)
    ):
        # "Did a deployment coincide…" names no release: find the unusual days, then look for deployments.
        intent["metrics"] = ["anomaly_activity"]
        intent["event_names"] = ["payment_failed"]
        intent["question_type"] = "descriptive"
        intent["expected_direction"] = "increase"
    elif re.search(r"payment.{0,14}(fail\w*|error\w*|declin\w*)", text) and use_funnel("payment_failure"):
        intent["expected_direction"] = "increase"
        intent["question_type"] = "diagnostic"
        intent["metrics"] = ["release_impact"] if release_ids else ["funnel_conversion"]
        intent["release_ids"] = release_ids
        if "payment_failed" in events:
            intent["metrics"].append("anomaly_activity")
            intent["event_names"] = ["payment_failed"]
        missing.extend(release_questions)
    elif re.search(r"\bhow many\b|\bcount\b|\bnumber of\b|\bactive users\b", text) and not re.search(r"\bconver\w*\b", text):
        named = [name for name in sorted(events, key=len, reverse=True)
                 if name in text or name.replace("_", " ") in text]
        synonyms = {
            "payment_completed": r"\b(purchas\w*|orders?|bought|sales?)\b", "user_registered": r"\b(sign[- ]?ups?|registr\w*|registered)\b",
            "app_opened": r"\b(active users|visit\w*|sessions?|opened|users)\b", "checkout_started": r"\bcheckouts?\b",
            "search_performed": r"\bsearch\w*\b",
        }
        if not named:
            named = [name for name, pattern in synonyms.items() if name in events and re.search(pattern, text)]
        users = re.search(r"\b(users|customers|people|shoppers|buyers)\b", text)
        intent["metrics"] = ["unique_users"] if users else ["event_count"]
        intent["event_names"] = named[:1]
        intent["question_type"] = "descriptive"
        if ordered_breakdowns:
            missing.append("Event counts need one specific segment value, for example Android rather than all operating systems.")
        if not named:
            missing.append("Which recorded event should be counted?")
    else:
        funnel = None
        if re.search(r"\b(onboard\w*|activation)\b", text):
            funnel = "onboarding"
        elif re.search(r"\bsearch\w*\b", text) and re.search(r"\b(conver\w*|purchas\w*|completion)\b", text):
            funnel = "search"
        elif re.search(r"\bpayment (success|completion|conversion)\b", text):
            funnel = "payment"
        elif re.search(
            r"\b(checkout|conver\w*|purchas\w*|funnel|cart|orders?|sales|metric anomaly|buying|abandon\w*)\b", text
        ) or (diagnostic and (release_ids or re.search(r"\bmetric\b", text))):
            funnel = "checkout"
        if funnel is None:
            missing.append(
                "I couldn't match this to a metric I can measure. Try naming one: checkout conversion, onboarding, "
                "retention, payment failures, negative feedback, event counts, or an experiment."
            )
        elif use_funnel(funnel):
            if diagnostic or release_ids:
                intent["question_type"] = "diagnostic"
                intent["metrics"] = ["release_impact"] if release_ids else ["funnel_conversion"]
                intent["release_ids"] = release_ids
                if ordered_breakdowns:
                    intent["segments"] = [item for item in segments if item["value"] is not None]
            elif ordered_breakdowns:
                intent["metrics"] = ["segment_conversion"]
            else:
                intent["metrics"] = ["funnel_conversion"]
            missing.extend(release_questions)
    return intent
