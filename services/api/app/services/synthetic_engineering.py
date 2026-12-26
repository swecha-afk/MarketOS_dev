from datetime import datetime, timedelta, timezone
from typing import Iterator
from uuid import uuid4


FEATURE_BLUEPRINTS = [
    ("checkout", "Checkout", "Shopping", "Checkout and cart handoff"),
    ("payment", "Payment", "Payments", "Payment authorization and completion"),
    ("onboarding", "Onboarding", "Growth", "Account and first-use setup"),
    ("search", "Search", "Discovery", "Search ranking and retrieval"),
    ("catalog", "Catalog", "Discovery", "Product catalog browsing"),
    ("address", "Address Entry", "Checkout", "Shipping address capture"),
    ("android", "Android App", "Platform", "Android application shell"),
]


def iter_shop_ease_engineering(
    *,
    workspace_id: str,
    product_id: str,
    now: datetime,
) -> dict:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must include a timezone")
    now = now.astimezone(timezone.utc)
    features = []
    for index in range(50):
        blueprint = FEATURE_BLUEPRINTS[index % len(FEATURE_BLUEPRINTS)]
        key = f"{blueprint[0]}-{index + 1:02d}"
        features.append({
            "id": str(uuid4()),
            "workspace_id": workspace_id,
            "product_id": product_id,
            "key": key,
            "name": f"{blueprint[1]} {index + 1:02d}",
            "description": blueprint[3],
            "area": blueprint[2],
            "owner": f"team-{(index % 6) + 1}",
            "affected_platforms": ["ios", "android", "web"] if index % 4 == 0 else ["android", "web"] if index % 3 == 0 else ["web"],
        })

    prs = []
    pr_feature_links = []
    for number in range(1, 201):
        feature_index = (number * 7) % 50
        feature = features[feature_index]
        area = feature["area"].lower()
        checkout_related = "checkout" in feature["key"] or "address" in feature["key"]
        payment_related = "payment" in feature["key"]
        if payment_related:
            change_type = "payment-integration"
            title = f"Improve payment failure handling #{number}"
        elif checkout_related:
            change_type = "checkout"
            title = f"Refine checkout handoff #{number}"
        elif "search" in feature["key"]:
            change_type = "search"
            title = f"Improve search ranking #{number}"
        elif "onboarding" in feature["key"]:
            change_type = "onboarding"
            title = f"Improve onboarding flow #{number}"
        else:
            change_type = "routine"
            title = f"Update {area} implementation #{number}"
        created_at = now - timedelta(days=180 - (number - 1) // 2)
        merged_at = created_at + timedelta(days=1, hours=(number % 12))
        prs.append({
            "id": str(uuid4()),
            "workspace_id": workspace_id,
            "product_id": product_id,
            "number": number,
            "title": title,
            "description": f"Deterministic {change_type} change for {feature['name']}.",
            "status": "merged",
            "author": f"engineer-{(number % 12) + 1}",
            "labels": [change_type, "bug" if number % 13 == 0 else "enhancement"],
            "affected_platforms": feature["affected_platforms"],
            "created_at": created_at,
            "merged_at": merged_at,
            "change_type": change_type,
        })
        pr_feature_links.append({
            "pull_request_number": number,
            "feature_key": feature["key"],
            "affected_platforms": feature["affected_platforms"],
        })

    releases = []
    release_pr_links = []
    release_feature_links = []
    deployments = []
    for release_index in range(30):
        released_at = now - timedelta(days=(29 - release_index) * 6)
        version = f"2.{release_index // 10}.{release_index % 10}"
        status = "deployed" if release_index < 29 else "in_progress"
        release = {
            "id": str(uuid4()),
            "workspace_id": workspace_id,
            "product_id": product_id,
            "name": f"ShopEase Release {release_index + 1}",
            "version": version,
            "description": "Scheduled ShopEase platform and feature update.",
            "status": status,
            "released_at": released_at,
        }
        releases.append(release)

        start_pr = release_index * 6 + 1
        release_pr_numbers = [number for number in range(start_pr, start_pr + 7) if number <= 200]
        if not release_pr_numbers:
            release_pr_numbers = [200]
        feature_keys = set()
        for pr_number in release_pr_numbers:
            pr_id = prs[pr_number - 1]["id"]
            release_pr_links.append({"release_id": release["id"], "pull_request_id": pr_id})
            feature_link = pr_feature_links[pr_number - 1]
            feature_keys.add(feature_link["feature_key"])
        for feature_key in feature_keys:
            feature = next(item for item in features if item["key"] == feature_key)
            release_feature_links.append({
                "release_id": release["id"],
                "feature_id": feature["id"],
                "affected_platforms": feature["affected_platforms"],
                "change_summary": f"Updated {feature['name']} in this release.",
            })

        deployments.append({
            "release_id": release["id"],
            "environment": "staging",
            "status": "succeeded",
            "deployed_at": released_at - timedelta(hours=5),
        })
        deployments.append({
            "release_id": release["id"],
            "environment": "production",
            "status": "succeeded" if release_index < 29 else "pending",
            "deployed_at": released_at,
        })

    return {
        "features": features,
        "pull_requests": prs,
        "pr_feature_links": pr_feature_links,
        "releases": releases,
        "release_pr_links": release_pr_links,
        "release_feature_links": release_feature_links,
        "deployments": deployments,
    }
