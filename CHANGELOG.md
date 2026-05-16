# Changelog

All notable changes to this project will be documented here. The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.0] — 2026-05-15

Initial public release. Extracted from a production AI coaching backend (`sales-coach`) and decoupled into a domain-agnostic library.

### Added
- **Architect** — LLM-once onboarding agent. Consumes a CDP network burst, classifies endpoints, produces a `SiteSchema` and `NetworkSignature` list.
- **Eavesdropper** — deterministic hot-path extraction. URL-signature match → JSON parse → dot-path extraction → schema validation.
- **Healer** — self-healing on extraction failure. Reprompts the LLM, persists corrections, recovers schema drift.
- **Endpoint vocabulary** — caller-supplied list of `EndpointType` definitions used in the LLM prompt. Default vocabulary ships with generic CRUD verbs (`list_records`, `detail_view`, `search`, `create_record`, etc.). Custom vocabularies can be merged via `merge_vocabularies()`.
- **LLM provider agnosticism** — works with Anthropic, OpenAI, Ollama, or pydantic-ai's `TestModel` via the standard `pydantic_ai.Agent(model=...)` abstraction.
- **No tenancy assumptions** — `organization_id` / `user_id` are the caller's concern. The library only manages site schemas, network events, and validation.
- 43 pytest cases covering Architect, Eavesdropper, Healer, and vocabulary merging.

### Known limitations
- Auth-protected endpoints (CSRF tokens, ephemeral session keys) are out of scope. The library captures and replays signatures; the caller is responsible for auth.
- LLM cost — Architect is expensive (one large prompt at onboarding). Eavesdropper is free at runtime. Healer fires only on schema mismatch.

[Unreleased]: https://github.com/axumquant/site-mapper-agents/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/axumquant/site-mapper-agents/releases/tag/v0.1.0
