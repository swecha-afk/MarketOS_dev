from datetime import datetime, timezone

from app.services.synthetic_engineering import iter_shop_ease_engineering


def test_synthetic_engineering_data_is_interconnected_and_at_scale():
    data = iter_shop_ease_engineering(
        workspace_id="workspace-1",
        product_id="product-1",
        now=datetime(2026, 12, 23, tzinfo=timezone.utc),
    )
    assert len(data["features"]) == 50
    assert len(data["pull_requests"]) == 200
    assert len(data["releases"]) == 30
    assert len(data["deployments"]) == 60
    assert len(data["pr_feature_links"]) == 200
    assert len(data["release_pr_links"]) >= 200

    feature_keys = {feature["key"] for feature in data["features"]}
    pr_feature_keys = {link["feature_key"] for link in data["pr_feature_links"]}
    assert pr_feature_keys <= feature_keys
    release_feature_keys = {
        next(feature["key"] for feature in data["features"] if feature["id"] == link["feature_id"])
        for link in data["release_feature_links"]
    }
    assert release_feature_keys <= feature_keys

    release_ids = {release["id"] for release in data["releases"]}
    assert all(link["release_id"] in release_ids for link in data["release_pr_links"])
    assert all(link["release_id"] in release_ids for link in data["release_feature_links"])

    labels = [label for pr in data["pull_requests"] for label in pr["labels"]]
    assert "checkout" in labels
    assert "payment-integration" in labels
    assert "routine" in labels
