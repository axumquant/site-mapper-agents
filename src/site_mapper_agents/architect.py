"""Architect Agent — LLM-once API discovery from a CDP burst.

The Architect is the first agent in the pipeline. When the caller
points the system at a new site, it:

1. Collects a burst of CDP network traffic (via any upstream forwarder).
2. Uses a pydantic-ai Agent to classify each endpoint's purpose
   (using a caller-supplied vocabulary).
3. Proposes a ``SiteSchema`` + ``NetworkSignature`` list for confirmation.
4. On confirmation, builds a ``MappedSite`` aggregate the
   Eavesdropper can extract from.

The LLM is called **once** during onboarding — never on the hot path.
The Architect never touches the DOM; it reads CDP traffic exclusively.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlparse

from pydantic_ai import Agent
from pydantic_ai.models import Model
from pydantic_ai.settings import ModelSettings

from .models import (
    DEFAULT_ONBOARDING_POLICY,
    ArchitectProposal,
    CDPNetworkEvent,
    DetectedEndpoint,
    EndpointType,
    MappedSite,
    NetworkSignature,
    OnboardingFailed,
    OnboardingPolicy,
    SiteMapped,
    SiteSchema,
    TargetField,
    UserIntent,
)
from .prompts import build_architect_system_prompt
from .vocabulary import default_vocabulary

log = logging.getLogger(__name__)


# Type alias for callers who want to inject a custom LLM classification
# function (e.g. to use a non-pydantic-ai backend or add caching).
LLMClassifyFn = Callable[
    [list[DetectedEndpoint], UserIntent, list[EndpointType]],
    Awaitable[ArchitectProposal],
]


class Architect:
    """Analyses CDP traffic bursts and proposes site schemas.

    Stateful within a single onboarding session: accumulates traffic
    samples, then produces a single ``ArchitectProposal`` when the
    caller signals "done".

    The LLM is called exactly once — to classify endpoints and infer
    field mappings from the accumulated traffic.

    Parameters
    ----------
    model:
        Any pydantic-ai ``Model`` instance (e.g.
        ``AnthropicModel("claude-sonnet-4-5")``,
        ``OpenAIModel("gpt-4o")``,
        ``TestModel()``). If ``None``, the Architect can still produce
        proposals via deterministic heuristic matching — but the
        classification will not be LLM-quality.
    vocabulary:
        List of ``EndpointType`` definitions the LLM may classify into.
        Defaults to a generic CRUD vocabulary suitable for any portal.
    policy:
        Sample-count thresholds for the onboarding session.
    model_settings:
        Optional pydantic-ai ``ModelSettings`` (max_tokens, temperature, etc.).
    """

    def __init__(
        self,
        *,
        model: Model | str | None = None,
        vocabulary: list[EndpointType] | None = None,
        policy: OnboardingPolicy = DEFAULT_ONBOARDING_POLICY,
        model_settings: ModelSettings | None = None,
    ) -> None:
        self._model = model
        self._vocabulary = vocabulary if vocabulary is not None else default_vocabulary()
        self._policy = policy
        self._model_settings = model_settings or ModelSettings(
            max_tokens=4096,
            temperature=0.2,
        )
        self._traffic_buffer: list[CDPNetworkEvent] = []
        self._click_count = 0

    # -- Properties ----------------------------------------------------------

    @property
    def sample_counts(self) -> dict[str, int]:
        return {
            "traffic": len(self._traffic_buffer),
            "clicks": self._click_count,
        }

    @property
    def vocabulary(self) -> list[EndpointType]:
        """Read-only view of the active endpoint vocabulary."""
        return list(self._vocabulary)

    # -- Public interface ----------------------------------------------------

    def record_traffic(self, event: CDPNetworkEvent) -> None:
        """Buffer a CDP network event during the onboarding flow.

        Events with no parsed JSON body are silently dropped — they
        cannot be classified or mapped to target fields.
        """
        if event.body and isinstance(event.body, dict):
            self._traffic_buffer.append(event)

    def record_click(self) -> None:
        """Record that the user performed a click action."""
        self._click_count += 1

    def has_enough_samples(self) -> bool:
        """True when both click and traffic thresholds are reached."""
        return self._policy.has_enough_samples(
            self._click_count,
            len(self._traffic_buffer),
        )

    def detect_endpoints(self) -> list[DetectedEndpoint]:
        """Extract unique endpoints from buffered traffic (no LLM needed).

        Deterministic pre-processing step run before the LLM
        classifies each endpoint's purpose.
        """
        seen: dict[str, DetectedEndpoint] = {}

        for event in self._traffic_buffer:
            key = f"{event.method}:{_strip_query(event.url)}"
            if key in seen:
                continue

            response_keys = (
                sorted(event.body.keys())
                if isinstance(event.body, dict)
                else []
            )

            seen[key] = DetectedEndpoint(
                url=_strip_query(event.url),
                method=event.method,
                response_keys=response_keys,
                frame_origin=event.frame_origin,
            )

        return list(seen.values())

    async def propose(
        self,
        *,
        target_url: str,
        user_intent: UserIntent,
        llm_classify: LLMClassifyFn | None = None,
    ) -> ArchitectProposal:
        """Produce a structured ArchitectProposal for the buffered traffic.

        Parameters
        ----------
        target_url:
            The base URL being mapped.
        user_intent:
            What the caller wants to extract.
        llm_classify:
            Optional async callable that overrides the default
            pydantic-ai classification. Useful for caching, custom
            providers, or stubbing in tests.
        """
        endpoints = self.detect_endpoints()

        if not endpoints:
            log.warning(
                "architect_no_endpoints traffic_count=%d",
                len(self._traffic_buffer),
            )
            return ArchitectProposal(
                site_display_name=target_url,
                confidence=0.0,
                warnings=["No API endpoints detected in CDP traffic"],
            )

        # ── Custom LLM classify callback (highest priority) ──────────────
        if llm_classify is not None:
            try:
                proposal = await llm_classify(
                    endpoints, user_intent, self._vocabulary
                )
                if isinstance(proposal, ArchitectProposal):
                    return proposal
            except Exception as exc:
                log.warning("architect_custom_llm_fallback error=%s", exc)

        # ── Default pydantic-ai classification path ──────────────────────
        if self._model is not None:
            try:
                return await self._classify_via_pai(endpoints, user_intent)
            except Exception as exc:
                log.warning("architect_pai_fallback error=%s", exc)

        # ── Deterministic heuristic fallback ─────────────────────────────
        return self._heuristic_proposal(target_url, user_intent, endpoints)

    def build_mapped_site(
        self,
        *,
        proposal: ArchitectProposal,
        target_url: str,
        user_intent: UserIntent,
    ) -> MappedSite:
        """Convert an approved ArchitectProposal into a MappedSite aggregate.

        Call this after the caller reviews and confirms the proposal.
        """
        schema = proposal.proposed_schema or SiteSchema(
            intent=user_intent,
            confidence=proposal.confidence,
        )
        signatures = proposal.proposed_signatures or []

        site = MappedSite(
            target_url=target_url,
            display_name=proposal.site_display_name,
            schemas=[schema],
            network_signatures=signatures,
        )

        if site.is_extractable:
            site.activate()

        return site

    def emit_event(
        self,
        site: MappedSite,
        *,
        success: bool = True,
        reason: str = "",
    ) -> SiteMapped | OnboardingFailed:
        """Create the appropriate domain event after onboarding."""
        if success:
            return SiteMapped(
                site_id=site.id,
                schema_count=len(site.schemas),
                signature_count=len(site.network_signatures),
            )
        return OnboardingFailed(
            site_id=site.id,
            reason=reason,
            raw_traffic_sample_count=len(self._traffic_buffer),
        )

    def reset(self) -> None:
        """Clear buffers for a new onboarding session."""
        self._traffic_buffer.clear()
        self._click_count = 0

    # -- Pydantic-AI classification ------------------------------------------

    async def _classify_via_pai(
        self,
        endpoints: list[DetectedEndpoint],
        intent: UserIntent,
    ) -> ArchitectProposal:
        """Run the Architect's pydantic-ai Agent against the buffered burst."""
        system_prompt = build_architect_system_prompt(self._vocabulary)

        agent: Agent[None, ArchitectProposal] = Agent(
            model=self._model,
            output_type=ArchitectProposal,
            system_prompt=system_prompt,
        )

        user_msg = json.dumps(
            {
                "target_fields": [
                    {
                        "name": f.name,
                        "type": f.field_type,
                        "description": f.description,
                    }
                    for f in intent.target_fields
                ],
                "detected_endpoints": [
                    {
                        "url": ep.url,
                        "method": ep.method,
                        "response_keys": ep.response_keys,
                        "frame_origin": ep.frame_origin,
                    }
                    for ep in endpoints
                ],
                "user_description": intent.description,
                "vocabulary_names": [ep.name for ep in self._vocabulary],
            },
            indent=2,
        )

        result = await agent.run(user_msg, model_settings=self._model_settings)
        return result.output

    # -- Deterministic fallback ----------------------------------------------

    def _heuristic_proposal(
        self,
        target_url: str,
        intent: UserIntent,
        endpoints: list[DetectedEndpoint],
    ) -> ArchitectProposal:
        """Build a best-effort proposal without LLM assistance.

        For each target field in the intent, scan endpoint response
        keys for fuzzy name matches. This works surprisingly well for
        APIs that use predictable key naming.
        """
        best_endpoint: DetectedEndpoint | None = None
        best_key_map: dict[str, str] = {}
        best_score = 0

        for endpoint in endpoints:
            key_map, score = self._match_fields_to_keys(
                intent.target_fields,
                endpoint.response_keys,
            )
            if score > best_score:
                best_score = score
                best_key_map = key_map
                best_endpoint = endpoint

        signatures: list[NetworkSignature] = []
        if best_endpoint and best_key_map:
            signatures.append(
                NetworkSignature(
                    endpoint_path=_extract_path(best_endpoint.url),
                    method=best_endpoint.method,
                    frame_origin=best_endpoint.frame_origin,
                    json_key_map=best_key_map,
                    response_sample_hash=_hash_keys(best_endpoint.response_keys),
                )
            )

        confidence = best_score / max(len(intent.target_fields), 1)
        schema = SiteSchema(intent=intent, confidence=confidence)

        return ArchitectProposal(
            site_display_name=_site_name_from_url(target_url),
            detected_endpoints=endpoints,
            proposed_schema=schema,
            proposed_signatures=signatures,
            confidence=confidence,
            reasoning=(
                f"Heuristic: matched {best_score}/{len(intent.target_fields)} fields"
            ),
        )

    @staticmethod
    def _match_fields_to_keys(
        fields: list[TargetField],
        response_keys: list[str],
    ) -> tuple[dict[str, str], int]:
        """Fuzzy-match TargetField names to JSON response keys.

        Returns (json_key_map, matched_count).
        """
        key_map: dict[str, str] = {}
        matched = 0

        flat_keys = {k.lower().replace("-", "_"): k for k in response_keys}

        for field in fields:
            normalized = field.name.lower().replace("-", "_")

            if normalized in flat_keys:
                key_map[field.name] = flat_keys[normalized]
                matched += 1
                continue

            for flat_key, original_key in flat_keys.items():
                if normalized in flat_key or flat_key in normalized:
                    key_map[field.name] = original_key
                    matched += 1
                    break

        return key_map, matched


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _strip_query(url: str) -> str:
    """Remove query parameters from a URL."""
    return url.split("?")[0]


def _extract_path(url: str) -> str:
    """Extract the path component from a URL."""
    return urlparse(url).path


def _site_name_from_url(url: str) -> str:
    """Generate a display name from a URL."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").replace("www.", "")
    path = (
        parsed.path.strip("/").split("/")[-1]
        if parsed.path.strip("/")
        else ""
    )
    if path:
        return f"{host.title()} — {path.replace('_', ' ').replace('-', ' ').title()}"
    return host.title()


def _hash_keys(keys: list[str]) -> str:
    """SHA-256 of sorted key list for drift detection."""
    key_str = json.dumps(sorted(keys), separators=(",", ":"))
    return hashlib.sha256(key_str.encode()).hexdigest()[:16]


# Keep the un-typed override hook available for callers that want to
# bypass the pydantic-ai path entirely (e.g. injecting a cached LLM).
__all__ = ["Architect", "LLMClassifyFn"]


# Suppress the "any" reference on LLMClassifyFn signature when this file is
# linted in strict mode.
_ANY: Any = None
