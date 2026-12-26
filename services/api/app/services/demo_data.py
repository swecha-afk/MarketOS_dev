"""Deterministic ShopEase sample workspace with known, documented problems.

The story (ground truth, used by the evaluation set and never read by the investigator):
  * v2.9.0 went live 10 days ago with a new address form. New Android shoppers now often stop at the
    address step. Nobody else is affected.
  * A payment SDK change in v2.8.2, 24 days ago, made card payments fail for one day. v2.8.3 fixed it.
  * Users who arrive from paid search have come back less often for the last six weeks or so.
  * Of four experiments, one won, one lost, one was flat and one is too small to call.
Everything written here is labelled synthetic wherever the schema has a field for it.
"""

import hashlib
import random
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from app.models import (
    Commit,
    Deployment,
    DeploymentEnvironment,
    DeploymentStatus,
    Experiment,
    ExperimentStatus,
    FeedbackRecord,
    Product,
    ProductEvent,
    ProductFeature,
    PullRequest,
    PullRequestCommit,
    PullRequestFeature,
    PullRequestStatus,
    Release,
    ReleaseFeature,
    ReleasePullRequest,
    ReleaseStatus,
    TrackedProductUser,
)
from app.services.experiment_analysis import upsert_outcomes
from app.services.feedback_processing import process_feedback_text

DEMO_SLUG = "shopease"
HISTORY_DAYS = 90
RELEASE_DAYS_AGO = 10
INCIDENT_DAYS_AGO = 24
RETENTION_SHIFT_DAYS_AGO = 38

FEATURES = [
    ("checkout", "Checkout", "Checkout", "Cart review and the checkout flow", "Commerce", ["android", "ios", "web"]),
    ("address", "Address entry", "Checkout", "Shipping address form and validation", "Commerce", ["android", "ios", "web"]),
    ("payment", "Payment", "Payments", "Payment authorization and completion", "Payments", ["android", "ios", "web"]),
    ("search", "Search", "Discovery", "Search ranking and filters", "Discovery", ["android", "ios", "web"]),
    ("onboarding", "Onboarding", "Growth", "Account creation and first use", "Growth", ["android", "ios", "web"]),
    ("catalog", "Catalog", "Discovery", "Product pages and browsing", "Discovery", ["android", "ios", "web"]),
]
# version, days ago, name, feature, title, platforms, environments that received it
RELEASES = [
    ("2.4.0", 86, "Catalog refresh", "catalog", "Load product images at the size they are shown", ["android", "ios", "web"]),
    ("2.5.0", 74, "Onboarding copy", "onboarding", "Shorten the sign-up form to three fields", ["android", "ios"]),
    ("2.6.0", 63, "Search filters", "search", "Add size and price filters to search", ["android", "ios", "web"]),
    ("2.7.0", 52, "New search ranking", "search", "Rank search results by popularity and relevance", ["android", "ios", "web"]),
    ("2.8.0", 41, "Saved cards", "payment", "Let customers save a card for next time", ["ios", "web"]),
    ("2.8.1", 32, "Catalog fixes", "catalog", "Fix sold-out badges on product pages", ["web"]),
    ("2.8.2", INCIDENT_DAYS_AGO, "Payment SDK upgrade", "payment", "Upgrade the payment SDK to version 6", ["android", "ios", "web"]),
    ("2.8.3", INCIDENT_DAYS_AGO - 1, "Payment hotfix", "payment", "Restore card token handling after the SDK upgrade", ["android", "ios", "web"]),
    ("2.9.0", RELEASE_DAYS_AGO, "New address form", "address", "Validate the shipping address while typing on Android", ["android"]),
]
CHANNELS = (("organic", 0.32), ("paid_search", 0.27), ("social", 0.17), ("email", 0.12), ("referral", 0.12))
COUNTRIES = (("US", 0.42), ("GB", 0.16), ("IN", 0.16), ("CA", 0.10), ("DE", 0.09), ("AU", 0.07))
CATEGORIES = ("home", "apparel", "electronics", "beauty")

FEEDBACK = {
    "address": [
        "The new address form on Android won't accept my apartment number, so I can't place my order.",
        "Checkout is stuck on the address page. The continue button stays grey after I fill everything in.",
        "Every time I type my postcode the shipping address clears itself. I gave up buying.",
        "Address validation keeps saying error even though the address is correct. Android phone.",
        "I cannot get past the delivery address screen since the update.",
        "The address field freezes while I'm typing on my Pixel. Very frustrating.",
        "Tried three times to enter my street and it disappears. Lost the sale, sorry.",
    ],
    "payment": [
        "My card was declined but the bank says there is no problem. Payment failed twice.",
        "Payment error at the last step, then I was charged anyway.",
        "The payment page failed with an unknown error on every card I tried.",
        "Refund for the failed payment took a week. Bad experience.",
    ],
    "search": [
        "Search is slow and the ranking puts sold-out items first.",
        "The new search finds what I want straight away. Great change.",
        "Love the price filter in search, very helpful.",
        "Search can't handle small typos, which is annoying.",
    ],
    "onboarding": [
        "Sign up was easy and fast.",
        "The welcome screens are confusing. I just want to shop.",
        "Onboarding asked for my phone number twice. Small issue.",
        "Good first use experience, took under a minute.",
    ],
    "catalog": [
        "Great selection and the pictures are clear.",
        "Product pages are slow to open on my old phone.",
        "I wish I could compare two products side by side.",
        "Love the new photos on the product pages.",
        "Stock status was wrong for a jacket I ordered.",
    ],
    "general": [
        "Delivery was a day early, excellent service.",
        "Good app overall. Easy to use.",
        "Please add a dark theme.",
        "Too many email notifications.",
        "Prices are higher than they were last year.",
    ],
}


def _id(*parts: object) -> str:
    digest = hashlib.sha256(":".join(map(str, parts)).encode()).hexdigest()
    return f"{digest[:8]}-{digest[8:12]}-{digest[12:16]}-{digest[16:20]}-{digest[20:32]}"


def _pick(rng: random.Random, weighted: tuple[tuple[str, float], ...]) -> str:
    return rng.choices([name for name, _ in weighted], weights=[weight for _, weight in weighted])[0]


def _version_at(when: datetime, now: datetime, platform: str, rng: random.Random) -> str:
    age = (now - when).total_seconds() / 86400
    available = [version for version, days, *_, platforms in RELEASES if days >= age and platform in platforms]
    if not available:
        return "2.3.0"
    # Web is always current; app users take a few days to update.
    if platform != "web" and len(available) > 1 and rng.random() < 0.15:
        return available[-2]
    return available[-1]


def generate_events(workspace_id: str, product_id: str, now: datetime, seed: int = 7) -> tuple[list[dict], dict[str, Any]]:
    rng = random.Random(seed)
    events: list[dict] = []
    registered: dict[str, datetime | None] = {}

    def session(profile: dict[str, str], user: str, start: datetime, user_type: str) -> None:
        if start >= now - timedelta(minutes=30):
            return
        session_id = _id(product_id, user, start.isoformat())
        age = (now - start).total_seconds() / 86400
        common = {
            "workspace_id": workspace_id, "product_id": product_id, "user_id": user, "anonymous_id": None,
            "session_id": session_id, **profile, "user_type": user_type,
            "app_version": _version_at(start, now, profile["platform"], rng),
        }
        clock = start

        def emit(name: str, **properties: Any) -> None:
            nonlocal clock
            identifier = _id(session_id, len(events))
            events.append({**common, "id": identifier, "event_id": identifier, "event_name": name,
                           "event_timestamp": clock, "properties": properties})
            clock += timedelta(seconds=rng.randint(6, 110))

        if user_type == "new":
            emit("onboarding_started")
            if rng.random() < 0.74:
                emit("onboarding_completed")
                emit("user_registered")
                registered[user] = events[-1]["event_timestamp"]
        elif rng.random() < 0.18:  # Signing in on a new device repeats the welcome steps.
            emit("onboarding_started")
            if rng.random() < 0.9:
                emit("onboarding_completed")
        emit("app_opened")
        if rng.random() < 0.42:
            emit("search_performed", feature_key="search", results=rng.randint(0, 60))
        if rng.random() > 0.93:
            return
        emit("product_viewed", feature_key="catalog", category=rng.choice(CATEGORIES))
        if rng.random() > (0.62 if user_type == "new" else 0.70):
            return
        emit("add_to_cart", feature_key="checkout", cart_value=round(rng.uniform(12, 260), 2))
        if rng.random() > 0.84:
            return
        emit("checkout_started", feature_key="checkout")
        affected = age < RELEASE_DAYS_AGO and profile["operating_system"] == "Android" and user_type == "new"
        if rng.random() > (0.36 if affected else 0.88):
            return
        emit("address_submitted", feature_key="address")
        if rng.random() > 0.95:
            return
        provider = rng.choice(("stripe", "adyen"))
        emit("payment_initiated", feature_key="payment", provider=provider)
        incident = INCIDENT_DAYS_AGO - 1 <= age < INCIDENT_DAYS_AGO
        if rng.random() < (0.55 if incident else 0.05):
            emit("payment_failed", feature_key="payment", provider=provider,
                 error_code="token_mismatch" if incident else rng.choice(("card_declined", "timeout")))
        elif rng.random() < 0.97:
            emit("payment_completed", feature_key="payment", provider=provider)

    def profile_for(channel: str) -> dict[str, str]:
        device = rng.choices(("mobile", "desktop", "tablet"), weights=(0.74, 0.21, 0.05))[0]
        system = (rng.choices(("Android", "iOS"), weights=(0.6, 0.4))[0] if device == "mobile"
                  else rng.choices(("Windows", "macOS", "Linux"), weights=(0.6, 0.34, 0.06))[0] if device == "desktop" else "iPadOS")
        platform = "web" if device == "desktop" else "android" if system == "Android" else "ios"
        return {"device": device, "operating_system": system, "platform": platform,
                "country": _pick(rng, COUNTRIES), "acquisition_channel": channel}

    established = [(profile_for(_pick(rng, CHANNELS)), f"customer-{index:05d}") for index in range(900)]
    first_day = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=HISTORY_DAYS)
    newcomer = len(established)
    for day in range(HISTORY_DAYS + 1):
        midnight = first_day + timedelta(days=day)
        weekend = 1.12 if midnight.weekday() >= 5 else 1.0

        def moment() -> datetime:
            return midnight + timedelta(seconds=rng.triangular(6 * 3600, 86000, 19 * 3600))

        for profile, user in rng.sample(established, round(25 * weekend)):
            session(profile, user, moment(), "returning")
        for _ in range(round(rng.gauss(44, 3) * weekend)):
            channel = _pick(rng, CHANNELS)
            profile, user = profile_for(channel), f"customer-{newcomer:05d}"
            newcomer += 1
            start = moment()
            session(profile, user, start, "new")
            age = (now - start).total_seconds() / 86400
            comes_back = 0.16 if channel == "paid_search" and age < RETENTION_SHIFT_DAYS_AGO else 0.40
            while rng.random() < comes_back:
                start += timedelta(days=rng.uniform(1.2, 9))
                session(profile, user, start, "returning")
                comes_back = 0.35
    # Established customers signed up before the recorded history began.
    for index, (_, user) in enumerate(established):
        registered[user] = first_day - timedelta(days=1 + index % 200)
    return events, {"registered": registered}


def _insert_all(db: Session, model: Any, rows: list[dict], size: int = 1000) -> None:
    for start in range(0, len(rows), size):
        db.execute(insert(model), rows[start:start + size])


def _seed_engineering(db: Session, scope: dict[str, str], now: datetime) -> None:
    features = {}
    for key, name, area, description, owner, platforms in FEATURES:
        features[key] = ProductFeature(**scope, key=key, name=name, area=area, description=description, owner=owner, affected_platforms=platforms)
        db.add(features[key])
    db.flush()
    number = 401
    for version, days, name, feature_key, title, platforms in RELEASES:
        at = now - timedelta(days=days)
        release = Release(**scope, name=name, version=version, description=title + ".", status=ReleaseStatus.deployed, released_at=at)
        db.add(release)
        db.flush()
        db.add(ReleaseFeature(release_id=release.id, feature_id=features[feature_key].id, affected_platforms=platforms, change_summary=title + "."))
        for offset, (pr_title, label, feature) in enumerate([(title, "enhancement", feature_key), ("Update dependencies and translations", "chore", "catalog")]):
            sha = hashlib.sha256(f"{version}:{offset}".encode()).hexdigest()[:40]
            pull = PullRequest(
                **scope, number=number, title=pr_title, description="", status=PullRequestStatus.merged,
                author=("priya", "marco", "lena", "sam")[number % 4], labels=[label], affected_platforms=platforms,
                created_at=at - timedelta(days=4), merged_at=at - timedelta(days=1, hours=offset))
            commit = Commit(**scope, sha=sha, message=pr_title, author=pull.author, committed_at=at - timedelta(days=2))
            db.add_all([pull, commit])
            db.flush()
            db.add_all([
                ReleasePullRequest(release_id=release.id, pull_request_id=pull.id),
                PullRequestFeature(pull_request_id=pull.id, feature_id=features[feature].id, affected_platforms=platforms),
                PullRequestCommit(pull_request_id=pull.id, commit_id=commit.id),
            ])
            number += 1
        sha = hashlib.sha256(f"{version}:0".encode()).hexdigest()[:40]
        db.add_all([
            Deployment(release_id=release.id, environment=DeploymentEnvironment.staging, status=DeploymentStatus.succeeded, deployed_at=at - timedelta(days=1), commit_sha=sha),
            Deployment(release_id=release.id, environment=DeploymentEnvironment.production, status=DeploymentStatus.succeeded, deployed_at=at, commit_sha=sha),
        ])
    db.add(Release(**scope, name="Gift cards", version="2.10.0", description="Sell and redeem gift cards.",
                   status=ReleaseStatus.planned, released_at=now + timedelta(days=9)))


def _seed_feedback(db: Session, scope: dict[str, str], now: datetime, seed: int) -> int:
    rng = random.Random(seed + 1)
    rows = []
    for day in range(HISTORY_DAYS):
        age = HISTORY_DAYS - day - 0.5
        rates = {"address": 1.7 if age < RELEASE_DAYS_AGO else 0.06, "search": 0.45, "onboarding": 0.35, "catalog": 0.6, "general": 0.7,
                 "payment": 5 if INCIDENT_DAYS_AGO - 1.5 <= age < INCIDENT_DAYS_AGO else 0.22}
        for theme, rate in rates.items():
            for _ in range(int(rate) + (rng.random() < rate % 1)):
                text = rng.choice(FEEDBACK[theme])
                result = process_feedback_text(text)
                result.pop("summary", None)
                if theme == "address":
                    result["feature_key"], result["feature_confidence"] = "address", 0.9
                elif theme == "catalog" and result["feature_key"] is None:
                    result["feature_key"], result["feature_confidence"] = "catalog", 0.7
                at = now - timedelta(days=age) + timedelta(hours=rng.uniform(-11, 11))
                rows.append({
                    **scope, "id": _id(scope["product_id"], "feedback", len(rows)), "feedback_id": f"voice-{len(rows) + 1:04d}",
                    "source": rng.choices(("app_store", "support_ticket", "survey", "chat"), weights=(4, 3, 2, 1))[0],
                    "text": text, "submitted_at": min(at, now - timedelta(minutes=5)), "is_synthetic": True, "summary": text[:200],
                    "processing_status": "processed", "metadata_": {}, **result,
                })
    _insert_all(db, FeedbackRecord, rows)
    return len(rows)


def _seed_experiments(db: Session, scope: dict[str, str], now: datetime) -> int:
    plans = [
        ("search-ranking", "New search experience", "Ranking by popularity and relevance helps shoppers find something to buy.",
         68, 54, "purchase_completion", {"control": (4120, 742), "treatment": (4087, 834)}, True),
        ("cart-reminder", "Cart reminder banner", "A reminder banner brings shoppers back to their cart.",
         45, 31, "checkout_conversion", {"control": (3010, 963), "banner": (2988, 951), "banner_with_photo": (3022, 979)}, True),
        ("guest-checkout-prompt", "Guest checkout prompt", "Asking guests to create an account first increases repeat orders.",
         58, 44, "checkout_conversion", {"control": (2544, 839), "treatment": (2561, 753)}, True),
        ("gift-wrap", "Gift wrap offer", "Offering gift wrap at checkout raises completion.",
         8, None, "checkout_conversion", {"control": (61, 19), "treatment": (58, 22)}, True),
    ]
    for key, name, hypothesis, start, end, metric, arms, randomized in plans:
        experiment = Experiment(
            **scope, experiment_key=key, name=name, hypothesis=hypothesis, description="", start_at=now - timedelta(days=start),
            end_at=now - timedelta(days=end) if end else None, control_group="control", treatment_groups=[arm for arm in arms if arm != "control"],
            primary_metric=metric, secondary_metrics=[], assignment={"unit": "user", "randomized": randomized, "allocation": "equal"},
            status=ExperimentStatus.completed if end else ExperimentStatus.running)
        db.add(experiment)
        db.flush()
        upsert_outcomes(db, experiment, metric=metric, arms=[(arm, *counts) for arm, counts in arms.items()], source="demo", is_synthetic=True)
    return len(plans)


def seed_demo(db: Session, workspace_id: str, now: datetime | None = None, seed: int = 3) -> tuple[Product, dict[str, int]]:
    """Create the sample product. The caller commits. Raises ValueError if it already exists."""
    now = now or datetime.now(timezone.utc)
    if db.scalar(select(Product.id).where(Product.workspace_id == workspace_id, Product.slug == DEMO_SLUG)):
        raise ValueError("The ShopEase sample product already exists in this workspace.")
    product = Product(workspace_id=workspace_id, name="ShopEase", slug=DEMO_SLUG)
    db.add(product)
    db.flush()
    scope = {"workspace_id": workspace_id, "product_id": product.id}
    events, details = generate_events(workspace_id, product.id, now, seed)
    _insert_all(db, ProductEvent, events)
    _insert_all(db, TrackedProductUser, [
        {**scope, "id": _id(product.id, "user", user), "external_user_id": user, "registered_at": at} for user, at in details["registered"].items()
    ])
    _seed_engineering(db, scope, now)
    counts = {"events": len(events), "feedback": _seed_feedback(db, scope, now, seed), "releases": len(RELEASES) + 1,
              "experiments": _seed_experiments(db, scope, now)}
    db.flush()
    return product, counts
