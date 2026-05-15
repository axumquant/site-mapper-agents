"""Eavesdropper Agent — live data extraction from CDP network traffic.

This is the operational hot-path agent. It runs against every captured
CDP event and must be sub-millisecond. **No LLM calls on the hot path.**
All intelligence is in Pydantic schema validation and JSON-path resolution.

Flow
----
1. A CDP event arrives (from any upstream forwarder).
2. The Eavesdropper matches the URL against registered
   ``NetworkSignature`` objects on each known ``MappedSite``.
3. If matched: parse the JSON body, resolve dot-notation paths,
   validate field presence.
4. If valid → return an ``ExtractionResult`` + ``ExtractionSucceeded`` event.
5. If invalid → return ``ExtractionFailed``, which downstream wiring
   forwards to the Healer.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections import deque
from typing import Any
from urllib.parse import urlparse

from .models import (
    DEFAULT_EXTRACTION_POLICY,
    CDPNetworkEvent,
    ExtractionFailed,
    ExtractionPolicy,
    ExtractionResult,
    ExtractionSucceeded,
    MappedSite,
    MappedSiteStatus,
    NetworkSignature,
    resolve_json_path,
)

log = logging.getLogger(__name__)


class Eavesdropper:
    """Validates live CDP traffic against registered site schemas.

    Pure Pydantic validation — no LLM calls. Designed for sub-millisecond
    latency on the hot path.
    """

    def __init__(
        self,
        *,
        policy: ExtractionPolicy = DEFAULT_EXTRACTION_POLICY,
    ) -> None:
        self._policy = policy
        self._recent_events: deque[CDPNetworkEvent] = deque(
            maxlen=policy.max_traffic_buffer_size,
        )
        self._extraction_count = 0
        self._failure_count = 0

    @property
    def stats(self) -> dict[str, int]:
        return {
            "extractions": self._extraction_count,
            "failures": self._failure_count,
            "buffered_events": len(self._recent_events),
        }

    # -- Public interface ----------------------------------------------------

    def ingest(
        self,
        event: CDPNetworkEvent,
        sites: list[MappedSite],
    ) -> tuple[
        ExtractionResult | None,
        ExtractionSucceeded | ExtractionFailed | None,
    ]:
        """Process a single CDP network event against all mapped sites.

        Returns
        -------
        tuple
            ``(result, domain_event)`` — ``result`` is the extracted
            data if successful, otherwise ``None``. ``domain_event`` is
            always emitted for matched signatures (success or failure),
            and is ``None`` if no signature matched.
        """
        self._recent_events.append(event)

        if not event.body or not isinstance(event.body, dict):
            return None, None

        for site in sites:
            if site.status not in (
                MappedSiteStatus.ACTIVE,
                MappedSiteStatus.DEGRADED,
            ):
                continue

            for sig in site.network_signatures:
                if not self._matches_signature(event, sig):
                    continue

                extracted, missing = self._extract_fields(event.body, sig)

                if missing:
                    self._failure_count += 1
                    fail_event = ExtractionFailed(
                        site_id=site.id,
                        intent_id=self._intent_id_for_signature(site, sig),
                        signature_id=sig.signature_id,
                        error=f"Missing fields: {', '.join(missing)}",
                        raw_payload_hash=self._hash_keys(event.body),
                    )
                    log.warning(
                        "extraction_failed site_id=%s signature_id=%s missing=%s",
                        site.id, sig.signature_id, missing,
                    )
                    return None, fail_event

                confidence = self._compute_confidence(extracted, sig)
                result = ExtractionResult(
                    intent_id=self._intent_id_for_signature(site, sig),
                    site_id=site.id,
                    data_payload=extracted,
                    confidence=confidence,
                    source_signature_id=sig.signature_id,
                    frame_origin=event.frame_origin,
                )

                self._extraction_count += 1
                success_event = ExtractionSucceeded(
                    site_id=site.id,
                    intent_id=result.intent_id,
                    confidence=confidence,
                    field_count=len(extracted),
                )
                log.info(
                    "extraction_succeeded site_id=%s fields=%s confidence=%.3f",
                    site.id, list(extracted.keys()), confidence,
                )
                return result, success_event

        return None, None

    # -- Matching logic ------------------------------------------------------

    @staticmethod
    def _matches_signature(
        event: CDPNetworkEvent, sig: NetworkSignature
    ) -> bool:
        """Check if a CDP event matches a registered NetworkSignature."""
        if sig.method.upper() != event.method.upper():
            return False

        # URL path check — the signature endpoint_path must appear in
        # the event URL. Allow trailing-slash differences.
        parsed = urlparse(event.url)
        event_path = parsed.path.rstrip("/")
        sig_path = sig.endpoint_path.rstrip("/")

        if (
            not event_path.endswith(sig_path)
            and sig_path not in event_path
        ):
            return False

        # Frame origin check — if the signature expects iframe traffic,
        # the event must come from the same origin.
        if sig.frame_origin:
            if not event.frame_origin:
                return False
            sig_origin = _normalize_origin(sig.frame_origin)
            event_origin = _normalize_origin(event.frame_origin)
            if sig_origin != event_origin:
                return False

        return True

    # -- Extraction logic ----------------------------------------------------

    @staticmethod
    def _extract_fields(
        body: dict[str, Any],
        sig: NetworkSignature,
    ) -> tuple[dict[str, Any], list[str]]:
        """Resolve all json_key_map paths against the response body.

        Returns ``(extracted_data, missing_fields)``.
        """
        extracted: dict[str, Any] = {}
        missing: list[str] = []

        for field_name, json_path in sig.json_key_map.items():
            value = resolve_json_path(body, json_path)
            if value is None:
                missing.append(field_name)
            else:
                extracted[field_name] = value

        return extracted, missing

    @staticmethod
    def _compute_confidence(
        extracted: dict[str, Any],
        sig: NetworkSignature,
    ) -> float:
        """Compute confidence as coverage of non-empty fields."""
        total_fields = len(sig.json_key_map)
        if total_fields == 0:
            return 0.0

        filled = sum(
            1
            for v in extracted.values()
            if v is not None and v != "" and v != []
        )
        return round(filled / total_fields, 3)

    @staticmethod
    def _intent_id_for_signature(
        site: MappedSite, sig: NetworkSignature
    ) -> str:
        """Find the intent_id associated with a signature.

        In the current data model every signature on a site applies to
        every schema's intent. If the site has multiple schemas, the
        first is returned. Callers can extend ``MappedSite`` with an
        explicit intent→signature map if they need finer linking.
        """
        if site.schemas and any(
            s.signature_id == sig.signature_id
            for s in site.network_signatures
        ):
            return site.schemas[0].intent.intent_id
        return "unknown"

    @staticmethod
    def _hash_keys(body: dict[str, Any]) -> str:
        """SHA-256 of the sorted top-level key set for drift detection."""
        key_str = json.dumps(sorted(body.keys()), separators=(",", ":"))
        return hashlib.sha256(key_str.encode()).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _normalize_origin(url: str) -> str:
    """Extract scheme + host from a URL for origin comparison."""
    parsed = urlparse(url if "://" in url else f"https://{url}")
    return f"{parsed.scheme}://{parsed.hostname}".lower()


__all__ = ["Eavesdropper"]
