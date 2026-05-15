"""Tests for the Eavesdropper agent."""

from __future__ import annotations

from site_mapper_agents import (
    CDPNetworkEvent,
    Eavesdropper,
    ExtractionFailed,
    ExtractionSucceeded,
    MappedSite,
    MappedSiteStatus,
    NetworkSignature,
    SiteSchema,
    TargetField,
    UserIntent,
)


def _site(
    json_key_map: dict[str, str] | None = None,
    endpoint_path: str = "/api/v2/accounts/",
    method: str = "GET",
    frame_origin: str | None = None,
    status: MappedSiteStatus = MappedSiteStatus.ACTIVE,
) -> MappedSite:
    intent = UserIntent(
        description="Account details",
        target_fields=[TargetField(name="account_id"), TargetField(name="email")],
    )
    sig = NetworkSignature(
        endpoint_path=endpoint_path,
        method=method,
        frame_origin=frame_origin,
        json_key_map=json_key_map or {
            "account_id": "data.client.id",
            "email": "data.client.email",
        },
    )
    return MappedSite(
        target_url="https://crm.example.com/accounts",
        schemas=[SiteSchema(intent=intent, confidence=0.95)],
        network_signatures=[sig],
        status=status,
    )


_UNSET = object()


def _event(
    url: str = "https://crm.example.com/api/v2/accounts/42",
    method: str = "GET",
    body=_UNSET,
    frame_origin: str | None = None,
) -> CDPNetworkEvent:
    if body is _UNSET:
        body = {"data": {"client": {"id": "acct_42", "email": "a@b.c"}}}
    return CDPNetworkEvent(
        request_id="r1",
        url=url,
        method=method,
        body=body,
        frame_origin=frame_origin,
    )


def test_ingest_returns_extraction_result_on_match() -> None:
    eaves = Eavesdropper()
    site = _site()
    result, evt = eaves.ingest(_event(), sites=[site])

    assert result is not None
    assert result.data_payload == {"account_id": "acct_42", "email": "a@b.c"}
    assert isinstance(evt, ExtractionSucceeded)
    assert evt.field_count == 2


def test_ingest_returns_failed_when_required_fields_missing() -> None:
    eaves = Eavesdropper()
    site = _site()
    event = _event(body={"data": {"client": {"id": "acct_42"}}})  # email missing
    result, evt = eaves.ingest(event, sites=[site])

    assert result is None
    assert isinstance(evt, ExtractionFailed)
    assert "email" in evt.error


def test_ingest_skips_archived_sites() -> None:
    eaves = Eavesdropper()
    site = _site(status=MappedSiteStatus.ARCHIVED)
    result, evt = eaves.ingest(_event(), sites=[site])
    assert result is None
    assert evt is None


def test_ingest_allows_degraded_sites_for_potential_healing() -> None:
    eaves = Eavesdropper()
    site = _site(status=MappedSiteStatus.DEGRADED)
    result, evt = eaves.ingest(_event(), sites=[site])
    # Degraded sites are still extracted from — the Healer monitors them
    assert result is not None
    assert isinstance(evt, ExtractionSucceeded)


def test_ingest_returns_none_when_no_signature_matches_url() -> None:
    eaves = Eavesdropper()
    site = _site(endpoint_path="/api/v2/users/")
    result, evt = eaves.ingest(_event(), sites=[site])
    assert result is None
    assert evt is None


def test_ingest_returns_none_when_method_differs() -> None:
    eaves = Eavesdropper()
    site = _site(method="POST")
    result, evt = eaves.ingest(_event(method="GET"), sites=[site])
    assert result is None
    assert evt is None


def test_ingest_drops_events_without_dict_body() -> None:
    eaves = Eavesdropper()
    site = _site()
    result, evt = eaves.ingest(_event(body=None), sites=[site])
    assert result is None
    assert evt is None


def test_iframe_origin_required_when_signature_demands_it() -> None:
    eaves = Eavesdropper()
    site = _site(frame_origin="https://embed.example.com")
    # Event without frame_origin should not match an iframe-bound signature
    result, evt = eaves.ingest(_event(frame_origin=None), sites=[site])
    assert result is None
    assert evt is None

    # Event with the wrong origin shouldn't match either
    result, evt = eaves.ingest(_event(frame_origin="https://other.example.com"), sites=[site])
    assert result is None
    assert evt is None

    # Event with matching origin should match
    result, evt = eaves.ingest(_event(frame_origin="https://embed.example.com"), sites=[site])
    assert result is not None


def test_compute_confidence_reflects_field_coverage() -> None:
    eaves = Eavesdropper()
    # Three fields in signature, but only one present
    site = _site(json_key_map={
        "account_id": "data.client.id",
        "email":      "data.client.email",
        "phone":      "data.client.phone",
    })
    event = _event(body={
        "data": {"client": {"id": "x", "email": "y", "phone": ""}}
    })
    result, _ = eaves.ingest(event, sites=[site])
    # Phone is "" → counted as not filled; coverage = 2/3
    assert result is not None
    assert 0.5 < result.confidence < 1.0


def test_stats_increments_on_success_and_failure() -> None:
    eaves = Eavesdropper()
    site = _site()
    eaves.ingest(_event(), sites=[site])
    assert eaves.stats["extractions"] == 1
    eaves.ingest(_event(body={"data": {"client": {"id": "x"}}}), sites=[site])
    assert eaves.stats["failures"] == 1


def test_signature_matches_when_path_is_suffix_of_url() -> None:
    """Ensure signature paths embedded in larger URLs still match."""
    eaves = Eavesdropper()
    site = _site(endpoint_path="/v2/accounts/")
    event = _event(url="https://crm.example.com/api/v2/accounts/99")
    result, _ = eaves.ingest(event, sites=[site])
    assert result is not None
