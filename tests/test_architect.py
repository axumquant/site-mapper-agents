"""Tests for the Architect agent."""

from __future__ import annotations

import pytest
from pydantic_ai.models.test import TestModel

from site_mapper_agents import (
    Architect,
    ArchitectProposal,
    CDPNetworkEvent,
    NetworkSignature,
    OnboardingPolicy,
    SiteSchema,
    TargetField,
    UserIntent,
    default_vocabulary,
)


def _intent() -> UserIntent:
    return UserIntent(
        description="Account details",
        target_fields=[
            TargetField(name="account_id"),
            TargetField(name="email"),
        ],
    )


def _make_burst() -> list[CDPNetworkEvent]:
    return [
        CDPNetworkEvent(
            request_id="r1",
            url="https://crm.example.com/api/accounts",
            method="GET",
            body={"items": [{"account_id": "x"}], "total": 1},
        ),
        CDPNetworkEvent(
            request_id="r2",
            url="https://crm.example.com/api/accounts/x",
            method="GET",
            body={"account_id": "x", "email": "a@b.c", "phone": "1"},
        ),
        CDPNetworkEvent(
            request_id="r3",
            url="https://crm.example.com/api/metrics",
            method="GET",
            body={"count": 5},
        ),
    ]


def test_architect_starts_with_empty_buffers() -> None:
    arch = Architect()
    assert arch.sample_counts == {"traffic": 0, "clicks": 0}


def test_record_traffic_filters_non_dict_bodies() -> None:
    arch = Architect()
    arch.record_traffic(CDPNetworkEvent(
        request_id="r", url="https://x", method="GET", body=None,
    ))
    arch.record_traffic(CDPNetworkEvent(
        request_id="r2", url="https://x", method="GET", body=[1, 2, 3],
    ))
    arch.record_traffic(CDPNetworkEvent(
        request_id="r3", url="https://x", method="GET", body={"a": 1},
    ))
    assert arch.sample_counts["traffic"] == 1


def test_has_enough_samples_uses_policy() -> None:
    policy = OnboardingPolicy(min_click_samples=2, min_traffic_samples=1)
    arch = Architect(policy=policy)
    arch.record_traffic(CDPNetworkEvent(
        request_id="r", url="https://x", method="GET", body={"a": 1},
    ))
    arch.record_click()
    assert not arch.has_enough_samples()
    arch.record_click()
    assert arch.has_enough_samples()


def test_detect_endpoints_deduplicates_by_method_and_path() -> None:
    arch = Architect()
    for ev in _make_burst():
        arch.record_traffic(ev)
    # Add a duplicate
    arch.record_traffic(CDPNetworkEvent(
        request_id="dup",
        url="https://crm.example.com/api/accounts/x?nocache=1",
        method="GET",
        body={"account_id": "x"},
    ))
    endpoints = arch.detect_endpoints()
    # 3 unique paths from the burst, the duplicate strips its query
    urls = [ep.url for ep in endpoints]
    assert len(urls) == len(set(urls))
    assert "https://crm.example.com/api/accounts/x" in urls


def test_propose_with_no_traffic_returns_zero_confidence_warning() -> None:
    import asyncio
    arch = Architect()
    proposal = asyncio.run(arch.propose(
        target_url="https://crm.example.com/accounts",
        user_intent=_intent(),
    ))
    assert proposal.confidence == 0.0
    assert proposal.warnings


@pytest.mark.asyncio
async def test_propose_heuristic_fallback_when_no_model() -> None:
    """With no LLM model, the Architect falls back to fuzzy field matching."""
    arch = Architect()  # no model
    for ev in _make_burst():
        arch.record_traffic(ev)

    proposal = await arch.propose(
        target_url="https://crm.example.com/accounts/x",
        user_intent=_intent(),
    )
    # The detail endpoint has both target field names — heuristic should find it
    assert proposal.confidence > 0
    assert len(proposal.proposed_signatures) >= 1
    sig = proposal.proposed_signatures[0]
    assert "account_id" in sig.json_key_map
    assert "email" in sig.json_key_map


@pytest.mark.asyncio
async def test_propose_uses_pai_when_model_provided() -> None:
    """With a TestModel returning a canned proposal, propose() returns it."""
    stub_proposal = ArchitectProposal(
        site_display_name="Stubbed Site",
        proposed_schema=SiteSchema(intent=_intent(), confidence=0.9),
        proposed_signatures=[
            NetworkSignature(
                endpoint_path="/api/accounts/",
                method="GET",
                json_key_map={"account_id": "id", "email": "email"},
            )
        ],
        confidence=0.9,
        reasoning="stub",
    )

    arch = Architect(
        model=TestModel(custom_output_args=stub_proposal.model_dump()),
    )
    for ev in _make_burst():
        arch.record_traffic(ev)

    proposal = await arch.propose(
        target_url="https://crm.example.com/accounts",
        user_intent=_intent(),
    )
    assert proposal.site_display_name == "Stubbed Site"
    assert proposal.confidence == pytest.approx(0.9)


@pytest.mark.asyncio
async def test_propose_falls_back_when_custom_llm_raises() -> None:
    async def broken_llm(_endpoints, _intent, _vocab):
        raise RuntimeError("simulated provider failure")

    arch = Architect()
    for ev in _make_burst():
        arch.record_traffic(ev)

    proposal = await arch.propose(
        target_url="https://crm.example.com/accounts",
        user_intent=_intent(),
        llm_classify=broken_llm,
    )
    # Fell back to heuristic — should still produce something
    assert proposal is not None


def test_build_mapped_site_activates_when_extractable() -> None:
    arch = Architect()
    proposal = ArchitectProposal(
        site_display_name="X",
        proposed_schema=SiteSchema(intent=_intent(), confidence=0.9),
        proposed_signatures=[
            NetworkSignature(
                endpoint_path="/api/x", method="GET",
                json_key_map={"account_id": "id"},
            )
        ],
        confidence=0.9,
    )
    site = arch.build_mapped_site(
        proposal=proposal,
        target_url="https://x.example.com",
        user_intent=_intent(),
    )
    assert site.is_extractable
    assert site.status.value == "active"


def test_reset_clears_buffers() -> None:
    arch = Architect()
    arch.record_traffic(CDPNetworkEvent(
        request_id="r", url="https://x", method="GET", body={"a": 1},
    ))
    arch.record_click()
    arch.reset()
    assert arch.sample_counts == {"traffic": 0, "clicks": 0}


def test_vocabulary_property_returns_copy() -> None:
    arch = Architect()
    vocab = arch.vocabulary
    vocab.clear()
    assert len(arch.vocabulary) > 0, "Internal vocabulary must be insulated"


def test_custom_vocabulary_is_used() -> None:
    from site_mapper_agents import define_endpoint_type
    custom = [define_endpoint_type(name="weird_thing", description="d")]
    arch = Architect(vocabulary=custom)
    assert len(arch.vocabulary) == 1
    assert arch.vocabulary[0].name == "weird_thing"


def test_default_vocabulary_used_when_not_supplied() -> None:
    arch = Architect()
    assert len(arch.vocabulary) == len(default_vocabulary())
