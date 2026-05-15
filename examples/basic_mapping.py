"""basic_mapping.py — onboard a fake CRM portal end to end.

Run::

    python examples/basic_mapping.py

This example uses ``TestModel`` so it runs without API keys. Replace it
with ``AnthropicModel("claude-sonnet-4-5")`` (or any other pydantic-ai
model) to see real LLM classification.
"""

from __future__ import annotations

import asyncio

from pydantic_ai.models.test import TestModel

from site_mapper_agents import (
    Architect,
    ArchitectProposal,
    CDPNetworkEvent,
    Eavesdropper,
    NetworkSignature,
    SiteSchema,
    TargetField,
    UserIntent,
)


def fake_cdp_burst() -> list[CDPNetworkEvent]:
    """Stand-in for a real CDP forwarder. Three endpoints, varying shapes."""
    return [
        CDPNetworkEvent(
            request_id="r1",
            url="https://crm.example.com/api/v2/accounts",
            method="GET",
            body={
                "items": [
                    {"id": "acct_1", "name": "Ada Lovelace"},
                    {"id": "acct_2", "name": "Grace Hopper"},
                ],
                "total": 2,
            },
        ),
        CDPNetworkEvent(
            request_id="r2",
            url="https://crm.example.com/api/v2/accounts/acct_1",
            method="GET",
            body={
                "data": {
                    "client": {
                        "account_id": "acct_1",
                        "email": "ada@example.com",
                        "phone": "+1-555-0100",
                    }
                }
            },
        ),
        CDPNetworkEvent(
            request_id="r3",
            url="https://crm.example.com/api/v2/metrics",
            method="GET",
            body={"count": 42, "active_users": 17},
        ),
    ]


def stub_proposal_for_test_model() -> ArchitectProposal:
    """Hand-crafted proposal — what a real LLM would produce for this site."""
    return ArchitectProposal(
        site_display_name="Example CRM — Account Detail",
        proposed_schema=SiteSchema(
            intent=UserIntent(
                description="Customer account details",
                target_fields=[
                    TargetField(name="account_id"),
                    TargetField(name="email"),
                ],
            ),
            confidence=0.92,
        ),
        proposed_signatures=[
            NetworkSignature(
                endpoint_path="/api/v2/accounts/",
                method="GET",
                json_key_map={
                    "account_id": "data.client.account_id",
                    "email": "data.client.email",
                },
            )
        ],
        confidence=0.92,
        reasoning="Detail endpoint cleanly carries both target fields.",
    )


async def main() -> None:
    intent = UserIntent(
        description="Customer account details",
        target_fields=[
            TargetField(name="account_id", description="Account UUID"),
            TargetField(name="email", description="Primary email"),
        ],
    )

    # Architect with TestModel (stub). For a real run, plug in a real provider.
    architect = Architect(
        model=TestModel(custom_output_args=stub_proposal_for_test_model().model_dump()),
    )

    for ev in fake_cdp_burst():
        architect.record_traffic(ev)
    architect.record_click()
    architect.record_click()
    architect.record_click()

    print(f"Sample counts: {architect.sample_counts}")

    proposal = await architect.propose(
        target_url="https://crm.example.com/accounts/acct_1",
        user_intent=intent,
    )
    print(f"Proposal: {proposal.site_display_name} (confidence={proposal.confidence})")
    print(f"Signatures: {len(proposal.proposed_signatures)}")

    site = architect.build_mapped_site(
        proposal=proposal,
        target_url="https://crm.example.com/accounts/acct_1",
        user_intent=intent,
    )
    print(f"Mapped site status: {site.status}")

    # Now switch to live extraction with the Eavesdropper.
    eaves = Eavesdropper()
    live_event = CDPNetworkEvent(
        request_id="live-1",
        url="https://crm.example.com/api/v2/accounts/acct_99",
        method="GET",
        body={
            "data": {
                "client": {
                    "account_id": "acct_99",
                    "email": "marie@example.com",
                }
            }
        },
    )
    result, evt = eaves.ingest(live_event, sites=[site])
    print(f"Extracted: {result.data_payload if result else None}")
    print(f"Event: {evt.event_type if evt else None}")


if __name__ == "__main__":
    asyncio.run(main())
