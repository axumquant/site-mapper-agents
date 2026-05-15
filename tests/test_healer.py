"""Tests for the Healer agent."""

from __future__ import annotations

import pytest

from site_mapper_agents import (
    CDPNetworkEvent,
    Eavesdropper,
    ExtractionFailed,
    Healer,
    HealerPatch,
    HealingPolicy,
    MappedSite,
    MappedSiteStatus,
    NetworkSignature,
    SchemaHealed,
    SemanticMatch,
    SiteSchema,
    TargetField,
    UserIntent,
)


def _site_with_old_shape() -> MappedSite:
    intent = UserIntent(
        description="Account",
        target_fields=[TargetField(name="account_id"), TargetField(name="email")],
    )
    return MappedSite(
        target_url="https://crm.example.com/accounts",
        schemas=[SiteSchema(intent=intent, confidence=0.95)],
        network_signatures=[
            NetworkSignature(
                signature_id="sig-1",
                endpoint_path="/api/v2/accounts/",
                method="GET",
                json_key_map={
                    "account_id": "data.client.account_id",
                    "email": "data.client.email",
                },
            )
        ],
        status=MappedSiteStatus.ACTIVE,
    )


def _failed_event_with_id(site_id, sig_id: str = "sig-1") -> ExtractionFailed:
    return ExtractionFailed(
        site_id=site_id,
        signature_id=sig_id,
        error="Missing fields: account_id, email",
        raw_payload_hash="abc",
    )


@pytest.mark.asyncio
async def test_diagnose_returns_zero_confidence_when_signature_not_found() -> None:
    site = _site_with_old_shape()
    healer = Healer()
    patch = await healer.diagnose(
        site=site,
        failed_event=_failed_event_with_id(site.id, sig_id="missing-sig"),
    )
    assert patch.confidence == 0.0
    assert "not found" in patch.reasoning.lower()


@pytest.mark.asyncio
async def test_diagnose_structural_match_when_path_still_exists() -> None:
    """When the old JSON path still exists in the new body, no LLM needed."""
    site = _site_with_old_shape()
    new_body = {
        "data": {
            "client": {
                "account_id": "acct_99",
                "email": "ada@example.com",
                "phone": "+1",
            }
        }
    }
    healer = Healer()
    patch = await healer.diagnose(
        site=site,
        failed_event=_failed_event_with_id(site.id),
        new_response_body=new_body,
    )
    assert patch.confidence == 1.0
    assert "structural" in patch.reasoning.lower()
    assert patch.new_key_map["account_id"] == "data.client.account_id"


@pytest.mark.asyncio
async def test_diagnose_fuzzy_fallback_finds_renamed_keys() -> None:
    """No LLM, but fuzzy matching catches leaf-name preservation."""
    site = _site_with_old_shape()
    # Renamed: data.client.account_id → data.client.id
    # Renamed: data.client.email      → data.client.contact.email
    new_body = {
        "data": {
            "client": {
                "id": "acct_99",
                "contact": {"email": "ada@example.com"},
            }
        }
    }
    healer = Healer()
    patch = await healer.diagnose(
        site=site,
        failed_event=_failed_event_with_id(site.id),
        new_response_body=new_body,
    )
    # The fuzzy fallback should find both fields via leaf matching
    assert "account_id" in patch.new_key_map
    assert "email" in patch.new_key_map
    assert patch.new_key_map["email"] == "data.client.contact.email"


@pytest.mark.asyncio
async def test_diagnose_uses_injected_llm_match() -> None:
    site = _site_with_old_shape()

    async def stub_llm(old_map, new_keys, unresolved):
        return HealerPatch(
            signature_id="sig-1",
            new_key_map={f: f"new.{f}" for f in unresolved},
            semantic_matches=[
                SemanticMatch(
                    old_key=f,
                    new_key=f"new.{f}",
                    match_type="semantic",
                    confidence=0.92,
                    reasoning="stubbed",
                )
                for f in unresolved
            ],
            confidence=0.92,
        )

    healer = Healer()
    patch = await healer.diagnose(
        site=site,
        failed_event=_failed_event_with_id(site.id),
        new_response_body={"completely": "different shape"},
        llm_semantic_match=stub_llm,
    )
    assert patch.new_key_map  # LLM contributed mappings
    assert all(v.startswith("new.") for v in patch.new_key_map.values())


def test_apply_patch_auto_applies_high_confidence() -> None:
    site = _site_with_old_shape()
    patch = HealerPatch(
        signature_id="sig-1",
        old_key_map={
            "account_id": "data.client.account_id",
            "email": "data.client.email",
        },
        new_key_map={
            "account_id": "data.client.id",
            "email": "data.client.contact.email",
        },
        confidence=0.95,
    )
    healer = Healer()
    applied, evt = healer.apply_patch(site, patch)
    assert applied
    assert isinstance(evt, SchemaHealed)
    # Signature was replaced in place
    sig = site.get_signature("sig-1")
    assert sig is not None
    assert sig.json_key_map["account_id"] == "data.client.id"


def test_apply_patch_rejects_low_confidence() -> None:
    site = _site_with_old_shape()
    patch = HealerPatch(
        signature_id="sig-1",
        new_key_map={},
        confidence=0.3,
    )
    healer = Healer()
    applied, _ = healer.apply_patch(site, patch)
    assert not applied
    # Site degraded after one failed attempt
    assert site.heal_attempts == 1


def test_apply_patch_marks_broken_after_too_many_failures() -> None:
    site = _site_with_old_shape()
    site.max_heal_attempts = 2
    patch = HealerPatch(signature_id="sig-1", confidence=0.1)

    healer = Healer()
    healer.apply_patch(site, patch)
    assert site.status == MappedSiteStatus.DEGRADED
    applied, _ = healer.apply_patch(site, patch)
    assert not applied
    # After 2 attempts at low confidence, site should be marked broken
    assert site.status == MappedSiteStatus.BROKEN


def test_apply_patch_returns_review_event_in_middle_zone() -> None:
    site = _site_with_old_shape()
    policy = HealingPolicy(
        min_semantic_confidence=0.5,
        auto_approve_above=0.9,
        require_human_review_below=0.75,
    )
    healer = Healer(policy=policy)
    patch = HealerPatch(
        signature_id="sig-1",
        new_key_map={"account_id": "x"},
        confidence=0.6,
        needs_human_review=True,
    )
    applied, evt = healer.apply_patch(site, patch)
    assert not applied
    assert "human review" in evt.reason.lower() or "review" in evt.reason.lower()


@pytest.mark.asyncio
async def test_healer_self_healing_loop_end_to_end() -> None:
    """Full loop: Eavesdropper fails → Healer fixes → Eavesdropper succeeds."""
    site = _site_with_old_shape()

    # New shape — leaf names preserved, structure changed
    new_shape_event = CDPNetworkEvent(
        request_id="ev-1",
        url="https://crm.example.com/api/v2/accounts/99",
        method="GET",
        body={
            "data": {
                "client": {
                    "id": "acct_99",
                    "contact": {"email": "ada@example.com"},
                }
            }
        },
    )

    # 1. Eavesdropper fails on the new shape
    eaves = Eavesdropper()
    result, evt = eaves.ingest(new_shape_event, sites=[site])
    assert result is None
    assert isinstance(evt, ExtractionFailed)

    # 2. Healer diagnoses + applies (with permissive policy for the demo)
    healer = Healer(
        policy=HealingPolicy(
            min_semantic_confidence=0.5,
            auto_approve_above=0.5,
            require_human_review_below=0.5,
        ),
    )
    patch = await healer.diagnose(
        site=site,
        failed_event=evt,
        new_response_body=new_shape_event.body,
    )
    applied, heal_evt = healer.apply_patch(site, patch)
    assert applied
    assert isinstance(heal_evt, SchemaHealed)
    assert site.status == MappedSiteStatus.ACTIVE

    # 3. Eavesdropper now succeeds on the same shape
    result, evt = eaves.ingest(new_shape_event, sites=[site])
    assert result is not None
    assert result.data_payload["account_id"] == "acct_99"
    assert result.data_payload["email"] == "ada@example.com"
