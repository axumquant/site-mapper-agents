"""LLM prompt templates used by the Architect and Healer.

The prompts are intentionally domain-neutral. The Architect prompt takes
a caller-supplied list of ``EndpointType`` definitions and embeds them
inline so the LLM classifies endpoints using the caller's vocabulary —
not a baked-in insurance/CRM/Salesforce taxonomy.

Public functions return ready-to-use system prompt strings. The user
message is constructed by the agents themselves (architect.py /
healer.py) because the input shape is well-known.
"""

from __future__ import annotations

from .models import EndpointType

# ---------------------------------------------------------------------------
# Architect — endpoint classification
# ---------------------------------------------------------------------------


_ARCHITECT_TEMPLATE = """You are a Site-Mapping Architect.

Your job: analyse a list of detected XHR/Fetch endpoints captured from a
browser session and determine (a) what each endpoint does and (b) which
ones contain the data fields the user wants to extract.

For each endpoint, classify its purpose using ONLY the categories below
and map response JSON keys to the user's target fields using
dot-notation paths.

# Endpoint vocabulary

You MUST classify each endpoint's ``likely_purpose`` as one of these
exact ``name`` strings (case-sensitive):

{vocabulary_block}

If none of the categories fit, use the literal string ``unknown``.

# Rules

- Use dot-notation for nested keys: "data.client.id" not just "id".
- If a target field appears in multiple endpoints, prefer the endpoint
  with the most complete data (more matching fields = higher confidence).
- If an endpoint has a non-null ``frame_origin``, it is iframe traffic.
  Carry the ``frame_origin`` through to any NetworkSignature you propose.
- Set ``confidence`` (overall) between 0.0 and 1.0 based on how certain
  you are about the field mappings. ``0.9+`` means near-certain across
  all required fields; ``0.6`` means uncertain on several fields.
- In ``reasoning``, briefly explain your classification logic (one or
  two sentences is fine).
- Never invent endpoint URLs or response keys that did not appear in
  the input.
"""


_HEALER_SYSTEM = """You are a Schema Healer for an API-discovery automation tool.

A previously working API endpoint has changed its JSON response
structure. You need to find where the old field data now lives in the
new response.

Given:
- The old JSON key map (field_name -> old_dot_path)
- The list of all available keys in the new response (dot-notation)
- The list of unresolved field names that could not be matched
  structurally (i.e. the old path no longer resolves)

For each unresolved field, find the most likely matching key in the new
response based on:
1. Semantic similarity (e.g. "first_name" ≈ "given_name").
2. Common API naming conventions (e.g. "id" ≈ "uuid" ≈ "record_id").
3. Positional context (e.g. same parent object, similar nesting depth).

# Rules

- Set ``confidence`` per match: 0.95+ for near-certain, 0.7-0.94 for
  likely, <0.7 for uncertain.
- If you cannot find a match for a field, leave it out — do not guess.
- Explain your reasoning for each match in one short sentence.
- The overall ``confidence`` you return is the MINIMUM across all
  semantic_matches you produced.
"""


def build_architect_system_prompt(vocabulary: list[EndpointType]) -> str:
    """Render the Architect system prompt with the caller's vocabulary.

    The vocabulary is embedded inline as a bullet list with descriptions
    and (when supplied) expected-field hints. This is the only place the
    caller's domain vocabulary becomes visible to the LLM.
    """
    lines: list[str] = []
    for ep in vocabulary:
        lines.append(f"- `{ep.name}` — {ep.description}")
        if ep.expected_fields:
            hints = ", ".join(ep.expected_fields)
            lines.append(f"    Common fields: {hints}")
    vocab_block = "\n".join(lines) if lines else "(no vocabulary supplied)"
    return _ARCHITECT_TEMPLATE.format(vocabulary_block=vocab_block)


def build_healer_system_prompt() -> str:
    """Return the Healer system prompt.

    The Healer is domain-agnostic — there is no per-call configuration
    that affects its prompt — so this is a no-arg helper for symmetry.
    """
    return _HEALER_SYSTEM


__all__ = [
    "build_architect_system_prompt",
    "build_healer_system_prompt",
]
