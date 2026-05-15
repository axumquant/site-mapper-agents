"""Shared entities and value objects for site-mapper-agents.

Every value object here is frozen — equality is by value, not identity.
``MappedSite`` is the mutable aggregate root; everything else is immutable.

These models are intentionally domain-neutral. The vocabulary that gives
``DetectedEndpoint.likely_purpose`` its meaning is supplied by the caller
via :mod:`site_mapper_agents.vocabulary`.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

# ---------------------------------------------------------------------------
# Endpoint type vocabulary primitive
# ---------------------------------------------------------------------------


class EndpointType(BaseModel):
    """A category of API endpoint that the Architect can classify into.

    Callers supply a list of ``EndpointType`` objects so the same
    algorithm can map Salesforce, HubSpot, generic CRUD portals, or any
    other browser-accessible site — the library never hardcodes a
    domain vocabulary.

    Attributes
    ----------
    name:
        Machine-readable identifier, e.g. ``"list_records"`` or ``"detail_view"``.
    description:
        Human/LLM-readable explanation of what this endpoint does on the site.
        The Architect's LLM prompt embeds this verbatim, so write it for
        the model: "Endpoint that returns a paginated list of records".
    expected_fields:
        Optional list of field names commonly seen on this endpoint type.
        Used as a hint in the prompt — not enforced. Helpful when the LLM
        struggles to distinguish similar endpoint shapes.
    """

    model_config = ConfigDict(frozen=True)

    name: str = Field(..., description="Machine-readable identifier")
    description: str = Field(..., description="Human-readable purpose")
    expected_fields: list[str] = Field(
        default_factory=list,
        description="Optional field-name hints embedded in the LLM prompt",
    )


# ---------------------------------------------------------------------------
# Target Field — a single data point the caller wants extracted
# ---------------------------------------------------------------------------


class TargetField(BaseModel):
    """One atomic piece of data the caller wants pulled from a page."""

    model_config = ConfigDict(frozen=True)

    name: str = Field(
        ...,
        description="Machine-readable field name, e.g. 'account_id'",
    )
    field_type: str = Field(
        default="str",
        description="Expected Python type: str | int | float | bool | date",
    )
    required: bool = True
    description: str = Field(
        default="",
        description="Human-readable purpose, e.g. 'Customer Account Identifier'",
    )
    validation_pattern: str | None = Field(
        default=None,
        description="Optional regex for domain validation",
    )


# ---------------------------------------------------------------------------
# User Intent — what the caller wants to extract from this site
# ---------------------------------------------------------------------------


class UserIntent(BaseModel):
    """Describes what data the caller wants to extract from a mapped page."""

    model_config = ConfigDict(frozen=True)

    intent_id: str = Field(default_factory=lambda: uuid4().hex[:12])
    description: str = Field(
        ...,
        description="Human-readable goal, e.g. 'Extract account ID and email'",
    )
    target_fields: list[TargetField] = Field(default_factory=list)

    @property
    def field_names(self) -> list[str]:
        return [f.name for f in self.target_fields]


# ---------------------------------------------------------------------------
# Network Signature — the XHR/Fetch endpoint + JSON key map
# ---------------------------------------------------------------------------


class NetworkSignature(BaseModel):
    """Maps a specific XHR/Fetch endpoint to the fields in a SiteSchema.

    The ``json_key_map`` uses dot-notation paths into the JSON response body:
        {"account_id": "data.client.id", "email": "data.client.email"}

    ``frame_origin`` is set when the traffic originates from an iframe.
    Eavesdroppers compare frame origins so iframe traffic doesn't get
    matched against parent-frame signatures.
    """

    model_config = ConfigDict(frozen=True)

    signature_id: str = Field(default_factory=lambda: uuid4().hex[:12])
    endpoint_path: str = Field(
        ...,
        description="URL path pattern, e.g. '/api/v2/records/detail'",
    )
    method: str = Field(default="GET", description="HTTP method: GET | POST | PUT")
    frame_origin: str | None = Field(
        default=None,
        description="Base URL of the iframe source, if any",
    )
    json_key_map: dict[str, str] = Field(
        default_factory=dict,
        description="Maps TargetField.name -> dot-notation JSON path",
    )
    response_sample_hash: str = Field(
        default="",
        description="SHA-256 of the top-level key set, for drift detection",
    )
    last_verified_at: datetime | None = None


# ---------------------------------------------------------------------------
# Site Schema — the extraction contract
# ---------------------------------------------------------------------------


class SiteSchema(BaseModel):
    """Defines the expected data structure for a mapped URL."""

    model_config = ConfigDict(frozen=True)

    schema_id: str = Field(default_factory=lambda: uuid4().hex[:12])
    intent: UserIntent
    pydantic_model_json: dict[str, Any] = Field(
        default_factory=dict,
        description="Optional JSON Schema dict for dynamic Pydantic model construction",
    )
    version: int = 1
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


# ---------------------------------------------------------------------------
# Extraction Result — output of a successful Eavesdropper extraction
# ---------------------------------------------------------------------------


class ExtractionResult(BaseModel):
    """Output of a validated data extraction from a mapped site."""

    model_config = ConfigDict(frozen=True)

    intent_id: str
    site_id: UUID
    data_payload: dict[str, Any] = Field(
        ...,
        description="Validated extracted data matching the SiteSchema",
    )
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    source_signature_id: str = Field(
        ...,
        description="Which NetworkSignature produced this extraction",
    )
    frame_origin: str | None = None
    extracted_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC)
    )


# ---------------------------------------------------------------------------
# CDP Network Event — raw traffic from the upstream interceptor
# ---------------------------------------------------------------------------


class CDPNetworkEvent(BaseModel):
    """A single network response captured by an upstream CDP forwarder.

    See ``@axumquant/cdp-network-interceptor`` for one such forwarder.
    Any source that produces this shape will work — the library never
    binds to a specific CDP transport.
    """

    model_config = ConfigDict(frozen=True)

    request_id: str
    url: str
    method: str = "GET"
    status_code: int = 200
    headers: dict[str, str] = Field(default_factory=dict)
    body: dict[str, Any] | list[Any] | None = None
    frame_origin: str | None = None
    target_id: str | None = Field(
        default=None,
        description="CDP Target ID — distinguishes parent page from iframe targets",
    )
    timestamp: float = Field(
        default_factory=lambda: datetime.now(UTC).timestamp()
    )


# ---------------------------------------------------------------------------
# Semantic Match — Healer's record of how a key was remapped
# ---------------------------------------------------------------------------


class SemanticMatch(BaseModel):
    """Records how the Healer matched an old JSON key to a new one."""

    model_config = ConfigDict(frozen=True)

    old_key: str
    new_key: str
    match_type: str = Field(
        default="semantic",
        description="How the match was found: 'exact' | 'semantic' | 'structural' | 'fuzzy'",
    )
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    reasoning: str = ""


# ---------------------------------------------------------------------------
# DetectedEndpoint — the Architect's pre-LLM view of a traffic sample
# ---------------------------------------------------------------------------


class DetectedEndpoint(BaseModel):
    """An XHR/Fetch endpoint the Architect found in a CDP burst."""

    model_config = ConfigDict(frozen=True)

    url: str
    method: str = "GET"
    response_keys: list[str] = Field(
        default_factory=list,
        description="Top-level keys found in the JSON response body",
    )
    frame_origin: str | None = None
    likely_purpose: str = Field(
        default="",
        description=(
            "The Architect's classification of this endpoint. The string must "
            "be the ``name`` of one of the EndpointType objects supplied as "
            "vocabulary, or 'unknown'."
        ),
    )


# ---------------------------------------------------------------------------
# ArchitectProposal — the Architect's structured output for one site
# ---------------------------------------------------------------------------


class ArchitectProposal(BaseModel):
    """The Architect's proposed mapping for a new site.

    Pydantic-AI produces this as a structured output. Callers typically
    present it to the user for confirmation before persisting a MappedSite.
    """

    site_display_name: str
    detected_endpoints: list[DetectedEndpoint] = Field(default_factory=list)
    proposed_schema: SiteSchema | None = None
    proposed_signatures: list[NetworkSignature] = Field(default_factory=list)
    inferred_fields: list[TargetField] = Field(
        default_factory=list,
        description="Fields the Architect detected without explicit user input",
    )
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    warnings: list[str] = Field(default_factory=list)
    reasoning: str = Field(
        default="",
        description="Brief explanation of how the Architect mapped the site",
    )


# ---------------------------------------------------------------------------
# HealerPatch — the Healer's structured output for one repair attempt
# ---------------------------------------------------------------------------


class HealerPatch(BaseModel):
    """The Healer's proposed fix for a broken NetworkSignature."""

    signature_id: str
    old_key_map: dict[str, str] = Field(default_factory=dict)
    new_key_map: dict[str, str] = Field(default_factory=dict)
    semantic_matches: list[SemanticMatch] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    needs_human_review: bool = False
    reasoning: str = ""


# ---------------------------------------------------------------------------
# MappedSite — the aggregate root carrying schemas + signatures + status
# ---------------------------------------------------------------------------


class MappedSiteStatus(StrEnum):
    """Lifecycle status of a mapped site."""

    ONBOARDING = "onboarding"   # Architect is still learning the site
    ACTIVE = "active"           # Eavesdropper is extracting successfully
    DEGRADED = "degraded"       # Healer is attempting repairs
    BROKEN = "broken"           # Healer gave up — needs human intervention
    ARCHIVED = "archived"       # User disabled this mapping


class MappedSite(BaseModel):
    """One URL the caller has mapped for automated extraction.

    Invariants:
        - A site must have ≥1 SiteSchema to be ACTIVE.
        - A site must have ≥1 NetworkSignature to be ACTIVE.
        - Only the Healer should transition from ACTIVE → DEGRADED → BROKEN.
        - Only the caller should transition to ARCHIVED.
    """

    model_config = ConfigDict(validate_assignment=True)

    id: UUID = Field(default_factory=uuid4)
    target_url: str = Field(
        ...,
        description="Base URL being mapped, e.g. 'https://crm.example.com/leads'",
    )
    display_name: str = Field(
        default="",
        description="User-friendly label, e.g. 'Example CRM — Lead View'",
    )
    schemas: list[SiteSchema] = Field(default_factory=list)
    network_signatures: list[NetworkSignature] = Field(default_factory=list)
    status: MappedSiteStatus = MappedSiteStatus.ONBOARDING
    heal_attempts: int = Field(
        default=0, description="Consecutive failed heal attempts"
    )
    max_heal_attempts: int = Field(
        default=3, description="After this many failures, status → BROKEN"
    )
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC)
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC)
    )

    # -- Aggregate behavior --------------------------------------------------

    @property
    def is_extractable(self) -> bool:
        """True if the site has at least one schema and one signature."""
        return bool(self.schemas) and bool(self.network_signatures)

    def activate(self) -> None:
        """Transition to ACTIVE after successful onboarding."""
        if not self.is_extractable:
            raise ValueError(
                "Cannot activate site without schemas and signatures"
            )
        self.status = MappedSiteStatus.ACTIVE
        self.heal_attempts = 0
        self._touch()

    def mark_degraded(self) -> None:
        self.status = MappedSiteStatus.DEGRADED
        self.heal_attempts += 1
        self._touch()

    def mark_healed(self) -> None:
        self.status = MappedSiteStatus.ACTIVE
        self.heal_attempts = 0
        self._touch()

    def mark_broken(self) -> None:
        self.status = MappedSiteStatus.BROKEN
        self._touch()

    def archive(self) -> None:
        self.status = MappedSiteStatus.ARCHIVED
        self._touch()

    def should_escalate(self) -> bool:
        return self.heal_attempts >= self.max_heal_attempts

    def add_schema(self, schema: SiteSchema) -> None:
        self.schemas.append(schema)
        self._touch()

    def add_signature(self, signature: NetworkSignature) -> None:
        self.network_signatures.append(signature)
        self._touch()

    def replace_signature(
        self, old_id: str, new_signature: NetworkSignature
    ) -> bool:
        """Replace a signature by ID. Returns True if found and replaced."""
        for idx, sig in enumerate(self.network_signatures):
            if sig.signature_id == old_id:
                self.network_signatures[idx] = new_signature
                self._touch()
                return True
        return False

    def get_signature(self, signature_id: str) -> NetworkSignature | None:
        for sig in self.network_signatures:
            if sig.signature_id == signature_id:
                return sig
        return None

    def _touch(self) -> None:
        self.updated_at = datetime.now(UTC)


# ---------------------------------------------------------------------------
# Policy dataclasses — pure business rules
# ---------------------------------------------------------------------------


from dataclasses import dataclass  # noqa: E402


@dataclass(frozen=True)
class HealingPolicy:
    """Controls how aggressively the Healer retries and when it gives up."""

    max_attempts: int = 3
    min_semantic_confidence: float = 0.70
    auto_approve_above: float = 0.90
    require_human_review_below: float = 0.75
    cooldown_seconds: float = 30.0

    def should_auto_apply(self, confidence: float) -> bool:
        return confidence >= self.auto_approve_above

    def needs_human_review(self, confidence: float) -> bool:
        return (
            self.min_semantic_confidence
            <= confidence
            < self.require_human_review_below
        )

    def should_reject(self, confidence: float) -> bool:
        return confidence < self.min_semantic_confidence


@dataclass(frozen=True)
class ExtractionPolicy:
    """Controls Eavesdropper behavior during live extraction."""

    min_extraction_confidence: float = 0.80
    max_stale_seconds: float = 300.0
    max_traffic_buffer_size: int = 200
    emit_partial_results: bool = False

    def is_confident(self, confidence: float) -> bool:
        return confidence >= self.min_extraction_confidence


@dataclass(frozen=True)
class OnboardingPolicy:
    """Controls Architect behavior during site mapping."""

    min_click_samples: int = 3
    min_traffic_samples: int = 5
    min_schema_confidence: float = 0.65
    max_onboarding_minutes: int = 15

    def has_enough_samples(self, clicks: int, traffic: int) -> bool:
        return (
            clicks >= self.min_click_samples
            and traffic >= self.min_traffic_samples
        )

    def is_confident(self, confidence: float) -> bool:
        return confidence >= self.min_schema_confidence


DEFAULT_HEALING_POLICY = HealingPolicy()
DEFAULT_EXTRACTION_POLICY = ExtractionPolicy()
DEFAULT_ONBOARDING_POLICY = OnboardingPolicy()


# ---------------------------------------------------------------------------
# Domain events
# ---------------------------------------------------------------------------


class AutomationEvent(BaseModel):
    """Base class for all site-mapper-agents domain events."""

    model_config = ConfigDict(frozen=True)

    event_type: str
    site_id: UUID
    timestamp: datetime = Field(
        default_factory=lambda: datetime.now(UTC)
    )
    metadata: dict[str, Any] = Field(default_factory=dict)


class SiteMapped(AutomationEvent):
    """Emitted when the Architect completes initial schema mapping."""

    event_type: str = "site_mapped"
    schema_count: int = 0
    signature_count: int = 0


class OnboardingFailed(AutomationEvent):
    """Emitted when the Architect cannot produce a viable mapping."""

    event_type: str = "onboarding_failed"
    reason: str = ""
    raw_traffic_sample_count: int = 0


class ExtractionSucceeded(AutomationEvent):
    """Emitted on every successful validated extraction."""

    event_type: str = "extraction_succeeded"
    intent_id: str = ""
    confidence: float = 1.0
    field_count: int = 0


class ExtractionFailed(AutomationEvent):
    """Emitted when the Eavesdropper cannot validate against the schema."""

    event_type: str = "extraction_failed"
    intent_id: str = ""
    signature_id: str = ""
    error: str = ""
    raw_payload_hash: str = ""


class SchemaHealed(AutomationEvent):
    """Emitted when the Healer auto-updates a broken NetworkSignature."""

    event_type: str = "schema_healed"
    signature_id: str = ""
    old_key_map: dict[str, str] = Field(default_factory=dict)
    new_key_map: dict[str, str] = Field(default_factory=dict)
    semantic_match_confidence: float = 0.0


class HealingFailed(AutomationEvent):
    """Emitted when the Healer fails a single repair attempt."""

    event_type: str = "healing_failed"
    signature_id: str = ""
    attempt: int = 0
    reason: str = ""


class SiteDegraded(AutomationEvent):
    """Emitted when the Healer exhausts all repair attempts."""

    event_type: str = "site_degraded"
    reason: str = ""
    total_heal_attempts: int = 0


# ---------------------------------------------------------------------------
# Shared JSON-path helper
# ---------------------------------------------------------------------------


def resolve_json_path(
    data: dict[str, Any] | list[Any] | None, path: str
) -> Any:
    """Resolve a dot-notation path into a nested JSON structure.

    Examples
    --------
    >>> resolve_json_path({"data": {"client": {"id": "ACME-42"}}}, "data.client.id")
    'ACME-42'

    >>> resolve_json_path({"items": [{"id": 1}]}, "items.0.id")
    1
    """
    if data is None:
        return None

    current: Any = data
    for key in path.split("."):
        if isinstance(current, dict):
            current = current.get(key)
        elif isinstance(current, (list, tuple)):
            try:
                current = current[int(key)]
            except (IndexError, ValueError):
                return None
        else:
            return None
        if current is None:
            return None
    return current


__all__ = [
    "DEFAULT_EXTRACTION_POLICY",
    "DEFAULT_HEALING_POLICY",
    "DEFAULT_ONBOARDING_POLICY",
    "ArchitectProposal",
    "AutomationEvent",
    "CDPNetworkEvent",
    "DetectedEndpoint",
    "EndpointType",
    "ExtractionFailed",
    "ExtractionPolicy",
    "ExtractionResult",
    "ExtractionSucceeded",
    "HealerPatch",
    "HealingFailed",
    "HealingPolicy",
    "MappedSite",
    "MappedSiteStatus",
    "NetworkSignature",
    "OnboardingFailed",
    "OnboardingPolicy",
    "SchemaHealed",
    "SemanticMatch",
    "SiteDegraded",
    "SiteMapped",
    "SiteSchema",
    "TargetField",
    "UserIntent",
    "resolve_json_path",
]
