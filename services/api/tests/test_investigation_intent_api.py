import json

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.llm_provider import (
    GeminiProvider,
    LLMProviderError,
    LLMProviderTimeoutError,
    MockLLMProvider,
    get_llm_provider,
)


def _intent_json(**overrides):
    value = {
        "objective": "Understand checkout conversion",
        "product_area": "Checkout",
        "metrics": ["funnel_conversion"],
        "time_range": None,
        "segments": [],
        "cohorts": [],
        "feature_keys": ["checkout"],
        "release_ids": [],
        "hypotheses": [
            {
                "hypothesis": "The release may have changed checkout conversion.",
                "evidence_to_check": ["Compare conversion before and after the release"],
            }
        ],
        "missing_information": [],
        "ambiguities": [],
    }
    value.update(overrides)
    return json.dumps(value)


def _create_user_and_product(client: TestClient, email: str):
    client.cookies.clear()
    client.headers.pop("X-MarketOS-CSRF-Token", None)
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "full_name": "Intent Analyst",
            "password": "password123",
            "workspace_name": f"Intent {email.split('@')[0]}",
        },
    )
    assert registration.status_code == 201
    headers = {"Authorization": f"Bearer {registration.json()['access_token']}"}
    product = client.post(
        "/api/v1/products",
        headers=headers,
        json={"name": "ShopEase Store", "slug": "store"},
    )
    assert product.status_code == 201
    return product.json()["id"], headers


def _add_feature(client: TestClient, headers, product_id):
    response = client.post(
        "/api/v1/releases/features",
        params={"product_id": product_id},
        headers=headers,
        json={
            "key": "checkout",
            "name": "Checkout",
            "description": "ShopEase checkout",
            "area": "Checkout",
            "affected_platforms": ["web"],
        },
    )
    assert response.status_code == 201


def test_intent_endpoint_requires_auth_and_authorized_product(client):
    anonymous = client.post(
        "/api/v1/investigations/interpret",
        json={"product_id": "not-visible", "question": "Investigate product trends"},
    )
    assert anonymous.status_code == 401

    product_id, headers = _create_user_and_product(client, "intent-a@shopease.demo")
    response = client.post(
        "/api/v1/investigations/interpret",
        headers=headers,
        json={"product_id": "not-visible", "question": "Investigate product trends"},
    )
    assert response.status_code == 404


def test_intent_endpoint_returns_structured_proposals_not_verified_evidence(client):
    product_id, headers = _create_user_and_product(client, "intent-structured@shopease.demo")
    _add_feature(client, headers, product_id)
    provider = MockLLMProvider(_intent_json())
    app.dependency_overrides[get_llm_provider] = lambda: provider
    try:
        response = client.post(
            "/api/v1/investigations/interpret",
            headers=headers,
            json={
                "product_id": product_id,
                "question": "Why did checkout conversion change after the release?",
            },
        )
    finally:
        app.dependency_overrides.pop(get_llm_provider, None)

    assert response.status_code == 200
    payload = response.json()
    assert payload["product_id"] == product_id
    assert payload["interpretation"]["metrics"] == ["funnel_conversion"]
    assert payload["interpretation"]["hypotheses"]
    assert payload["evidence_retrieved"] is False
    assert "No database evidence was retrieved or verified" in payload["grounding_notice"]
    assert len(provider.calls) == 1


@pytest.mark.parametrize(
    ("provider", "expected_status", "expected_detail"),
    [
        (GeminiProvider(api_key=None, model="gemini-test"), 503, "Set GEMINI_API_KEY"),
        (MockLLMProvider("not-json"), 502, "invalid JSON"),
    ],
)
def test_intent_endpoint_surfaces_missing_key_and_invalid_model_output(
    client, provider, expected_status, expected_detail
):
    product_id, headers = _create_user_and_product(
        client,
        f"intent-error-{expected_status}@shopease.demo",
    )
    app.dependency_overrides[get_llm_provider] = lambda: provider
    try:
        response = client.post(
            "/api/v1/investigations/interpret",
            headers=headers,
            json={"product_id": product_id, "question": "Investigate product trends"},
        )
    finally:
        app.dependency_overrides.pop(get_llm_provider, None)

    assert response.status_code == expected_status
    assert expected_detail in response.json()["detail"]


def test_intent_endpoint_maps_provider_timeout_to_gateway_timeout(client):
    class TimeoutProvider:
        async def generate_json(self, *, system_instruction: str, user_prompt: str) -> str:
            raise LLMProviderTimeoutError("Gemini request timed out")

    product_id, headers = _create_user_and_product(client, "intent-timeout@shopease.demo")
    app.dependency_overrides[get_llm_provider] = TimeoutProvider
    try:
        response = client.post(
            "/api/v1/investigations/interpret",
            headers=headers,
            json={"product_id": product_id, "question": "Investigate product trends"},
        )
    finally:
        app.dependency_overrides.pop(get_llm_provider, None)

    assert response.status_code == 504
    assert response.json()["detail"] == "Gemini request timed out"


def test_intent_endpoint_maps_provider_failure_to_bad_gateway(client):
    class FailedProvider:
        async def generate_json(self, *, system_instruction: str, user_prompt: str) -> str:
            raise LLMProviderError("Gemini rejected the interpretation request (400)")

    product_id, headers = _create_user_and_product(client, "intent-provider-failure@shopease.demo")
    app.dependency_overrides[get_llm_provider] = FailedProvider
    try:
        response = client.post(
            "/api/v1/investigations/interpret",
            headers=headers,
            json={"product_id": product_id, "question": "Investigate product trends"},
        )
    finally:
        app.dependency_overrides.pop(get_llm_provider, None)

    assert response.status_code == 502
    assert "Gemini rejected" in response.json()["detail"]


def test_intent_endpoint_rejects_unknown_feature_and_workspace_crossing(client):
    product_id, headers = _create_user_and_product(client, "intent-isolation-a@shopease.demo")
    _add_feature(client, headers, product_id)
    provider = MockLLMProvider(_intent_json(feature_keys=["foreign-feature"]))
    app.dependency_overrides[get_llm_provider] = lambda: provider
    try:
        bad_reference = client.post(
            "/api/v1/investigations/interpret",
            headers=headers,
            json={"product_id": product_id, "question": "Investigate checkout"},
        )
    finally:
        app.dependency_overrides.pop(get_llm_provider, None)
    assert bad_reference.status_code == 502
    assert "unsupported product feature" in bad_reference.json()["detail"]

    foreign_product, _foreign_headers = _create_user_and_product(
        client,
        "intent-isolation-b@shopease.demo",
    )
    foreign_provider = MockLLMProvider(_intent_json())
    app.dependency_overrides[get_llm_provider] = lambda: foreign_provider
    try:
        cross_workspace = client.post(
            "/api/v1/investigations/interpret",
            headers=headers,
            json={"product_id": foreign_product, "question": "Investigate checkout"},
        )
    finally:
        app.dependency_overrides.pop(get_llm_provider, None)
    assert cross_workspace.status_code == 404
    assert foreign_provider.calls == []
