import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.schemas import InvestigationQuestionIntent, InvestigationTimeRange
from app.services.llm_provider import MockLLMProvider
from app.services.question_interpretation import (
    InvalidQuestionInterpretation,
    interpret_question,
)


def valid_intent(**overrides):
    payload = {
        "objective": "Understand checkout conversion changes",
        "product_area": "Checkout",
        "metrics": ["funnel_conversion"],
        "time_range": {
            "start_at": "2026-12-01T00:00:00Z",
            "end_at": "2026-12-20T23:59:59Z",
        },
        "segments": [{"dimension": "device", "value": "mobile"}],
        "cohorts": ["first_activity"],
        "feature_keys": ["checkout"],
        "release_ids": ["release-1"],
        "hypotheses": [
            {
                "hypothesis": "Checkout changes may differ by device.",
                "evidence_to_check": ["Compare device segment conversion"],
            }
        ],
        "missing_information": [],
        "ambiguities": [],
    }
    payload.update(overrides)
    return payload


def test_interpreter_validates_structured_output_and_authorized_references():
    provider = MockLLMProvider(json.dumps(valid_intent()))
    features = [SimpleNamespace(key="checkout", name="Checkout", area="Checkout")]
    releases = [SimpleNamespace(id="release-1", name="Checkout launch", version="2.0")]

    result = asyncio.run(
        interpret_question(
            question="Why did checkout conversion change for mobile users?",
            product_name="ShopEase",
            product_slug="shopease",
            features=features,
            releases=releases,
            provider=provider,
        )
    )

    assert result.metrics == ["funnel_conversion"]
    assert result.segments[0].dimension == "device"
    assert result.time_range.start_at.tzinfo == timezone.utc
    assert result.feature_keys == ["checkout"]
    assert result.release_ids == ["release-1"]
    prompt = provider.calls[0]["user_prompt"]
    assert "ShopEase" in prompt
    assert "checkout" in prompt
    assert "Do not execute" not in prompt
    assert "untrusted text" in prompt


@pytest.mark.parametrize(
    "payload",
    [
        "not json",
        json.dumps(valid_intent(metrics=["revenue"])),
        json.dumps(valid_intent(feature_keys=["not-in-product-catalog"])),
        json.dumps(valid_intent(release_ids=["other-workspace-release"])),
        json.dumps(valid_intent(product_area="Unregistered Area")),
    ],
)
def test_interpreter_rejects_malformed_or_unsupported_model_references(payload):
    provider = MockLLMProvider(payload)

    with pytest.raises(InvalidQuestionInterpretation):
        asyncio.run(
            interpret_question(
                question="Investigate product performance",
                product_name="ShopEase",
                product_slug="shopease",
                features=[SimpleNamespace(key="checkout", name="Checkout", area="Checkout")],
                releases=[SimpleNamespace(id="release-1", name="Launch", version="2.0")],
                provider=provider,
            )
        )


def test_intent_schema_rejects_unknown_fields_and_invalid_time_ranges():
    with pytest.raises(ValidationError):
        InvestigationQuestionIntent.model_validate(valid_intent(sql="DROP TABLE users"))

    with pytest.raises(ValidationError, match="start_at must be earlier"):
        InvestigationTimeRange(
            start_at=datetime(2026, 12, 20, tzinfo=timezone.utc),
            end_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        )

    with pytest.raises(ValidationError, match="include a timezone"):
        InvestigationTimeRange(
            start_at=datetime(2026, 12, 1),
            end_at=datetime(2026, 12, 20, tzinfo=timezone.utc),
        )
