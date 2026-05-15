"""Healer Agent — self-healing schema repair when sites change their API shape.

The Healer subscribes to ``ExtractionFailed`` events. When the
Eavesdropper detects a broken ``NetworkSignature`` (missing JSON keys),
the Healer:

1. Compares the old JSON key set against the new response shape.
2. Resolves what it can deterministically (structural & fuzzy matching).
3. For unresolved fields, uses a pydantic-ai Agent to produce a
   ``HealerPatch`` — a proposed re-mapping of old keys → new keys based
   on semantic similarity.
4. If confidence ≥ ``HealingPolicy.auto_approve_above`` → auto-applies.
5. If confidence is in the review zone → returns ``needs_human_review``.
6. If confidence < ``min_semantic_confidence`` → rejects, marks site
   DEGRADED or BROKEN.

Design notes
------------
- The Healer is event-driven, not polling.
- Each repair attempt is idempotent — the patch is a pure function of
  ``(old_key_map, new_response_keys)``.
- The LLM is only called for semantic matching — structural matches
  (same key name, different nesting) are handled deterministically.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic_ai import Agent
from pydantic_ai.models import Model
from pydantic_ai.settings import ModelSettings

from .models import (
    DEFAULT_HEALING_POLICY,
    ExtractionFailed,
    HealerPatch,
    HealingFailed,
    HealingPolicy,
    MappedSite,
    NetworkSignature,
    SchemaHealed,
    SemanticMatch,
    SiteDegraded,
)
from .prompts import build_healer_system_prompt

log = logging.getLogger(__name__)


# Type alias for callers that want to override the default pydantic-ai
# semantic-matching call (e.g. for caching or alternate providers).
LLMSemanticMatchFn = Callable[
    [dict[str, str], list[str], list[str]],
    Awaitable[HealerPatch],
]


class Healer:
    """Self-healing agent that repairs broken NetworkSignatures.

    Pure business logic — no direct infrastructure access. The caller
    invokes ``diagnose()`` and ``apply_patch()`` after receiving
    extraction-failure events.

    Parameters
    ----------
    model:
        Any pydantic-ai ``Model`` instance for semantic key matching.
        Optional — if not provided, the Healer falls back to fuzzy
        string matching.
    policy:
        Thresholds controlling auto-apply / human-review / reject.
    model_settings:
        Optional ``ModelSettings`` for the underlying pydantic-ai call.
    """

    def __init__(
        self,
        *,
        model: Model | str | None = None,
        policy: HealingPolicy = DEFAULT_HEALING_POLICY,
        model_settings: ModelSettings | None = None,
    ) -> None:
        self._model = model
        self._policy = policy
        self._model_settings = model_settings or ModelSettings(
            max_tokens=2048,
            temperature=0.1,
        )
        self._heal_count = 0
        self._reject_count = 0

    @property
    def stats(self) -> dict[str, int]:
        return {"healed": self._heal_count, "rejected": self._reject_count}

    # -- Public interface ----------------------------------------------------

    async def diagnose(
        self,
        *,
        site: MappedSite,
        failed_event: ExtractionFailed,
        new_response_body: dict[str, Any] | None = None,
        llm_semantic_match: LLMSemanticMatchFn | None = None,
    ) -> HealerPatch:
        """Analyse a failed extraction and produce a repair patch.

        Parameters
        ----------
        site:
            The ``MappedSite`` with the broken signature.
        failed_event:
            The ``ExtractionFailed`` event from the Eavesdropper.
        new_response_body:
            The actual JSON body that caused the failure, if available.
            Used for structural matching.
        llm_semantic_match:
            Optional async callable that overrides the default
            pydantic-ai semantic match. Useful for caching, stubbing,
            or swapping providers.
        """
        signature = site.get_signature(failed_event.signature_id)
        if signature is None:
            log.warning(
                "healer_signature_not_found site_id=%s signature_id=%s",
                site.id, failed_event.signature_id,
            )
            return HealerPatch(
                signature_id=failed_event.signature_id,
                confidence=0.0,
                reasoning="Signature not found on site",
            )

        old_key_map = dict(signature.json_key_map)
        new_keys = (
            _flatten_keys(new_response_body) if new_response_body else []
        )

        # ── Structural matching (deterministic, no LLM) ──────────────────
        structural_matches = self._structural_match(old_key_map, new_keys)

        # If structural matching resolves everything, skip the LLM.
        resolved_field_names = {m.old_key for m in structural_matches}
        unresolved = [
            field_name
            for field_name in old_key_map
            if field_name not in resolved_field_names
        ]

        if not unresolved:
            new_key_map = {m.old_key: m.new_key for m in structural_matches}
            confidence = (
                min(m.confidence for m in structural_matches)
                if structural_matches
                else 0.0
            )
            return HealerPatch(
                signature_id=failed_event.signature_id,
                old_key_map=old_key_map,
                new_key_map=new_key_map,
                semantic_matches=structural_matches,
                confidence=confidence,
                needs_human_review=self._policy.needs_human_review(confidence),
                reasoning="All fields resolved via structural matching",
            )

        # ── LLM semantic matching ────────────────────────────────────────
        llm_callable = llm_semantic_match or self._build_pai_callable()

        if llm_callable is not None:
            try:
                llm_patch = await llm_callable(
                    old_key_map, new_keys, unresolved
                )
                if isinstance(llm_patch, HealerPatch):
                    all_matches = (
                        structural_matches + llm_patch.semantic_matches
                    )
                    merged_map = {
                        m.old_key: m.new_key for m in structural_matches
                    }
                    merged_map.update(llm_patch.new_key_map)
                    overall_confidence = (
                        min(m.confidence for m in all_matches)
                        if all_matches
                        else llm_patch.confidence
                    )
                    return HealerPatch(
                        signature_id=failed_event.signature_id,
                        old_key_map=old_key_map,
                        new_key_map=merged_map,
                        semantic_matches=all_matches,
                        confidence=overall_confidence,
                        needs_human_review=self._policy.needs_human_review(
                            overall_confidence
                        ),
                        reasoning=(
                            f"Structural: {len(structural_matches)}, "
                            f"LLM: {len(llm_patch.semantic_matches)}"
                        ),
                    )
            except Exception as exc:
                log.warning("healer_llm_fallback error=%s", exc)

        # ── Fuzzy fallback ───────────────────────────────────────────────
        fuzzy_matches = self._fuzzy_match(old_key_map, new_keys, unresolved)
        all_matches = structural_matches + fuzzy_matches

        new_key_map = {m.old_key: m.new_key for m in all_matches}
        confidence = (
            min(m.confidence for m in all_matches) if all_matches else 0.0
        )

        return HealerPatch(
            signature_id=failed_event.signature_id,
            old_key_map=old_key_map,
            new_key_map=new_key_map,
            semantic_matches=all_matches,
            confidence=confidence,
            needs_human_review=self._policy.needs_human_review(confidence),
            reasoning=(
                f"Structural: {len(structural_matches)}, "
                f"Fuzzy: {len(fuzzy_matches)}, "
                f"Unresolved: {len(unresolved) - len(fuzzy_matches)}"
            ),
        )

    def apply_patch(
        self,
        site: MappedSite,
        patch: HealerPatch,
    ) -> tuple[bool, SchemaHealed | HealingFailed | SiteDegraded]:
        """Apply a HealerPatch to the MappedSite if policy allows.

        Returns ``(applied, domain_event)``.
        """
        # Reject low-confidence patches outright.
        if self._policy.should_reject(patch.confidence):
            self._reject_count += 1
            site.mark_degraded()

            if site.should_escalate():
                site.mark_broken()
                return False, SiteDegraded(
                    site_id=site.id,
                    reason=(
                        f"Healer confidence {patch.confidence:.2f} "
                        f"below threshold after {site.heal_attempts} attempts"
                    ),
                    total_heal_attempts=site.heal_attempts,
                )

            return False, HealingFailed(
                site_id=site.id,
                signature_id=patch.signature_id,
                attempt=site.heal_attempts,
                reason=(
                    f"Confidence {patch.confidence:.2f} below minimum "
                    f"{self._policy.min_semantic_confidence}"
                ),
            )

        # In the review zone — do not auto-apply.
        if patch.needs_human_review and not self._policy.should_auto_apply(
            patch.confidence
        ):
            return False, HealingFailed(
                site_id=site.id,
                signature_id=patch.signature_id,
                attempt=site.heal_attempts,
                reason=(
                    f"Confidence {patch.confidence:.2f} requires human review"
                ),
            )

        # Auto-apply.
        new_sig = NetworkSignature(
            signature_id=patch.signature_id,
            endpoint_path=self._find_endpoint_path(site, patch.signature_id),
            method=self._find_method(site, patch.signature_id),
            frame_origin=self._find_frame_origin(site, patch.signature_id),
            json_key_map=patch.new_key_map,
        )

        replaced = site.replace_signature(patch.signature_id, new_sig)
        if not replaced:
            return False, HealingFailed(
                site_id=site.id,
                signature_id=patch.signature_id,
                attempt=site.heal_attempts,
                reason="Signature not found for replacement",
            )

        site.mark_healed()
        self._heal_count += 1

        return True, SchemaHealed(
            site_id=site.id,
            signature_id=patch.signature_id,
            old_key_map=patch.old_key_map,
            new_key_map=patch.new_key_map,
            semantic_match_confidence=patch.confidence,
        )

    # -- Pydantic-AI wiring --------------------------------------------------

    def _build_pai_callable(self) -> LLMSemanticMatchFn | None:
        """Return a closure that invokes the pydantic-ai Agent for matching.

        Returns ``None`` if no model was configured.
        """
        if self._model is None:
            return None

        model = self._model
        settings = self._model_settings

        async def _call(
            old_key_map: dict[str, str],
            new_keys: list[str],
            unresolved: list[str],
        ) -> HealerPatch:
            agent: Agent[None, HealerPatch] = Agent(
                model=model,
                output_type=HealerPatch,
                system_prompt=build_healer_system_prompt(),
            )

            user_msg = json.dumps(
                {
                    "old_key_map": old_key_map,
                    "new_available_keys": new_keys,
                    "unresolved_fields": unresolved,
                },
                indent=2,
            )

            result = await agent.run(user_msg, model_settings=settings)
            return result.output

        return _call

    # -- Matching strategies -------------------------------------------------

    @staticmethod
    def _structural_match(
        old_key_map: dict[str, str],
        new_keys: list[str],
    ) -> list[SemanticMatch]:
        """Find fields whose JSON path still exists (exact match)."""
        matches: list[SemanticMatch] = []
        new_key_set = set(new_keys)

        for field_name, old_path in old_key_map.items():
            if old_path in new_key_set:
                matches.append(
                    SemanticMatch(
                        old_key=field_name,
                        new_key=old_path,
                        match_type="exact",
                        confidence=1.0,
                        reasoning="JSON path still exists in new response",
                    )
                )

        return matches

    @staticmethod
    def _fuzzy_match(
        old_key_map: dict[str, str],
        new_keys: list[str],
        unresolved: list[str],
    ) -> list[SemanticMatch]:
        """Fuzzy-match unresolved fields by comparing path leaf names."""
        matches: list[SemanticMatch] = []

        for field_name in unresolved:
            old_path = old_key_map.get(field_name, "")
            old_leaf = old_path.rsplit(".", 1)[-1].lower().replace("-", "_")

            best_match: str | None = None
            best_score = 0.0

            for new_key in new_keys:
                new_leaf = (
                    new_key.rsplit(".", 1)[-1].lower().replace("-", "_")
                )

                # Exact leaf match — path restructured but leaf preserved.
                if old_leaf == new_leaf:
                    best_match = new_key
                    best_score = 0.85
                    break

                # Substring match.
                if old_leaf in new_leaf or new_leaf in old_leaf:
                    score = 0.65
                    if score > best_score:
                        best_match = new_key
                        best_score = score

            if best_match is not None:
                matches.append(
                    SemanticMatch(
                        old_key=field_name,
                        new_key=best_match,
                        match_type="fuzzy",
                        confidence=best_score,
                        reasoning=(
                            f"Leaf-name match: {old_leaf} ~ "
                            f"{best_match.rsplit('.', 1)[-1]}"
                        ),
                    )
                )

        return matches

    # -- Helpers -------------------------------------------------------------

    @staticmethod
    def _find_endpoint_path(site: MappedSite, sig_id: str) -> str:
        sig = site.get_signature(sig_id)
        return sig.endpoint_path if sig else ""

    @staticmethod
    def _find_method(site: MappedSite, sig_id: str) -> str:
        sig = site.get_signature(sig_id)
        return sig.method if sig else "GET"

    @staticmethod
    def _find_frame_origin(site: MappedSite, sig_id: str) -> str | None:
        sig = site.get_signature(sig_id)
        return sig.frame_origin if sig else None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _flatten_keys(
    data: dict[str, Any] | None,
    prefix: str = "",
) -> list[str]:
    """Recursively flatten a nested dict into dot-notation key paths.

    Example
    -------
    >>> _flatten_keys({"data": {"client": {"id": "X"}}})
    ['data', 'data.client', 'data.client.id']
    """
    if data is None:
        return []

    keys: list[str] = []
    for key, value in data.items():
        full_key = f"{prefix}.{key}" if prefix else key
        keys.append(full_key)
        if isinstance(value, dict):
            keys.extend(_flatten_keys(value, full_key))

    return keys


__all__ = ["Healer", "LLMSemanticMatchFn"]
