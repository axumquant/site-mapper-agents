"""site-mapper-agents — LLM-once API discovery + self-healing extraction.

Public API
----------

Agents:
    Architect    — onboards a site from a CDP burst; produces a SiteSchema.
    Eavesdropper — hot-path extraction; pure Pydantic validation, no LLM.
    Healer       — repairs broken signatures when sites change their API shape.

Models (entities + value objects):
    SiteSchema, NetworkSignature, CDPNetworkEvent,
    ExtractionResult, MappedSite, MappedSiteStatus,
    TargetField, UserIntent, DetectedEndpoint,
    ArchitectProposal, HealerPatch, SemanticMatch,
    EndpointType.

Vocabulary helpers:
    default_vocabulary       — generic CRUD endpoint vocabulary.
    define_endpoint_type     — define a custom endpoint type.
    merge_vocabularies       — combine multiple vocabularies.

Policies:
    OnboardingPolicy, ExtractionPolicy, HealingPolicy
    (and their DEFAULT_* singletons).

Domain events:
    SiteMapped, OnboardingFailed,
    ExtractionSucceeded, ExtractionFailed,
    SchemaHealed, HealingFailed, SiteDegraded.

Utilities:
    resolve_json_path — dot-notation JSON path resolver.
"""

from __future__ import annotations

from .architect import Architect, LLMClassifyFn
from .eavesdropper import Eavesdropper
from .healer import Healer, LLMSemanticMatchFn
from .models import (
    DEFAULT_EXTRACTION_POLICY,
    DEFAULT_HEALING_POLICY,
    DEFAULT_ONBOARDING_POLICY,
    ArchitectProposal,
    AutomationEvent,
    CDPNetworkEvent,
    DetectedEndpoint,
    EndpointType,
    ExtractionFailed,
    ExtractionPolicy,
    ExtractionResult,
    ExtractionSucceeded,
    HealerPatch,
    HealingFailed,
    HealingPolicy,
    MappedSite,
    MappedSiteStatus,
    NetworkSignature,
    OnboardingFailed,
    OnboardingPolicy,
    SchemaHealed,
    SemanticMatch,
    SiteDegraded,
    SiteMapped,
    SiteSchema,
    TargetField,
    UserIntent,
    resolve_json_path,
)
from .vocabulary import (
    default_vocabulary,
    define_endpoint_type,
    merge_vocabularies,
)

__version__ = "0.1.0"

__all__ = [
    "DEFAULT_EXTRACTION_POLICY",
    "DEFAULT_HEALING_POLICY",
    "DEFAULT_ONBOARDING_POLICY",
    "Architect",
    "ArchitectProposal",
    "AutomationEvent",
    "CDPNetworkEvent",
    "DetectedEndpoint",
    "Eavesdropper",
    "EndpointType",
    "ExtractionFailed",
    "ExtractionPolicy",
    "ExtractionResult",
    "ExtractionSucceeded",
    "Healer",
    "HealerPatch",
    "HealingFailed",
    "HealingPolicy",
    "LLMClassifyFn",
    "LLMSemanticMatchFn",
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
    "__version__",
    "default_vocabulary",
    "define_endpoint_type",
    "merge_vocabularies",
    "resolve_json_path",
]
