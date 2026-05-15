"""self_healing.py — show the Healer auto-recovering from a schema mismatch.

We construct a MappedSite whose signature uses the OLD API shape, then
feed a CDP event with the NEW shape. The Eavesdropper reports
ExtractionFailed; the Healer diagnoses, the patch auto-applies, and a
re-extract on the same event then succeeds.

Run::

    python examples/self_healing.py
"""

from __future__ import annotations

import asyncio

from site_mapper_agents import (
    CDPNetworkEvent,
    Eavesdropper,
    ExtractionFailed,
    Healer,
    MappedSite,
    MappedSiteStatus,
    NetworkSignature,
    SiteSchema,
    TargetField,
    UserIntent,
)


def build_initial_site() -> MappedSite:
    """A site that was mapped some time ago — old key paths."""
    intent = UserIntent(
        description="Customer account details",
        target_fields=[
            TargetField(name="account_id"),
            TargetField(name="email"),
        ],
    )

    return MappedSite(
        target_url="https://crm.example.com/accounts",
        display_name="Example CRM",
        schemas=[SiteSchema(intent=intent, confidence=0.95)],
        network_signatures=[
            NetworkSignature(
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


async def main() -> None:
    site = build_initial_site()

    # Simulate the vendor changing their response shape:
    # data.client.account_id → data.client.id
    # data.client.email      → data.client.contact.email
    new_shape_event = CDPNetworkEvent(
        request_id="live-99",
        url="https://crm.example.com/api/v2/accounts/acct_99",
        method="GET",
        body={
            "data": {
                "client": {
                    "id": "acct_99",
                    "contact": {
                        "email": "ada@example.com",
                        "phone": "+1-555-0100",
                    },
                }
            }
        },
    )

    eaves = Eavesdropper()
    result, evt = eaves.ingest(new_shape_event, sites=[site])

    print(f"First extraction attempt:")
    print(f"  result = {result}")
    print(f"  event  = {evt.event_type if evt else None}")
    assert isinstance(evt, ExtractionFailed), "Expected an ExtractionFailed event"
    print(f"  error  = {evt.error}")
    print()

    # Healer runs in fallback mode (no LLM model passed) — it uses
    # structural + fuzzy matching alone. The leaf names "id" and "email"
    # are still present, so fuzzy matching finds them.
    healer = Healer()
    patch = await healer.diagnose(
        site=site,
        failed_event=evt,
        new_response_body=new_shape_event.body,
    )
    print(f"Healer patch:")
    print(f"  confidence = {patch.confidence}")
    print(f"  new_key_map = {patch.new_key_map}")
    print(f"  reasoning = {patch.reasoning}")
    print()

    # Heal policy uses min_semantic_confidence=0.70 by default. The fuzzy
    # matcher returns 0.85 for exact leaf-name hits, so the patch is
    # in the "needs human review" zone (0.70-0.75 by default) or
    # "auto-apply" depending on tuning. For the demo we relax the policy.
    from site_mapper_agents import HealingPolicy
    permissive_healer = Healer(
        policy=HealingPolicy(
            min_semantic_confidence=0.5,
            auto_approve_above=0.5,
            require_human_review_below=0.5,
        )
    )
    patch = await permissive_healer.diagnose(
        site=site,
        failed_event=evt,
        new_response_body=new_shape_event.body,
    )
    applied, heal_event = permissive_healer.apply_patch(site, patch)
    print(f"Patch applied: {applied}")
    print(f"Heal event: {heal_event.event_type}")
    print(f"Site status: {site.status}")
    print()

    # Re-run the same event through the Eavesdropper — should succeed now.
    result, evt = eaves.ingest(new_shape_event, sites=[site])
    print(f"Second extraction attempt:")
    print(f"  result.data_payload = {result.data_payload if result else None}")
    print(f"  event = {evt.event_type if evt else None}")


if __name__ == "__main__":
    asyncio.run(main())
