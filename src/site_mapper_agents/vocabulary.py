"""Endpoint-type vocabularies for the Architect.

The Architect's LLM prompt embeds a list of ``EndpointType`` definitions
that constrain how it classifies endpoints. The library ships a
generic CRUD-shaped default vocabulary, and exposes a helper to define
custom ones.

Example
-------
>>> from site_mapper_agents.vocabulary import default_vocabulary, define_endpoint_type
>>> vocab = default_vocabulary()
>>> custom = vocab + [define_endpoint_type(
...     name="invoice_pdf_download",
...     description="Streaming download of a generated invoice PDF",
...     expected_fields=["invoice_id", "pdf_url"],
... )]
"""

from __future__ import annotations

from .models import EndpointType

# ---------------------------------------------------------------------------
# Generic CRUD vocabulary — sensible default for any browser-accessible portal
# ---------------------------------------------------------------------------


_GENERIC_VOCABULARY: tuple[EndpointType, ...] = (
    EndpointType(
        name="list_records",
        description=(
            "Returns a paginated list of records of one entity type. "
            "Usually fired by a table/grid view. Response typically contains "
            "an array under keys like 'items', 'results', 'data', or 'records'."
        ),
        expected_fields=["items", "results", "total", "page", "page_size"],
    ),
    EndpointType(
        name="detail_view",
        description=(
            "Returns a single record's full detail, usually after the user "
            "clicked into a row from a list view. Response is typically an "
            "object keyed by 'data', 'record', or the entity name itself."
        ),
        expected_fields=["id", "data", "record", "attributes"],
    ),
    EndpointType(
        name="search",
        description=(
            "Returns filtered/searched records based on user query input. "
            "Often a POST with a query body, or a GET with rich query params. "
            "Response shape mirrors list_records but tied to a query."
        ),
        expected_fields=["query", "filters", "results", "matches", "count"],
    ),
    EndpointType(
        name="create_record",
        description=(
            "Creates a new record. Typically POST or PUT. Response usually "
            "echoes the created entity with a server-assigned id."
        ),
        expected_fields=["id", "created_at", "data"],
    ),
    EndpointType(
        name="update_record",
        description=(
            "Updates an existing record. Typically PATCH/PUT/POST. Response "
            "usually returns the updated entity or a status acknowledgement."
        ),
        expected_fields=["id", "updated_at", "data"],
    ),
    EndpointType(
        name="delete_record",
        description=(
            "Deletes a record. Typically DELETE. Response is usually empty "
            "or a status acknowledgement."
        ),
        expected_fields=["id", "deleted", "status"],
    ),
    EndpointType(
        name="reference_data",
        description=(
            "Returns reference/lookup data — dropdown options, enum values, "
            "static config the page needs to render. Fired once per page load."
        ),
        expected_fields=["options", "values", "config", "settings"],
    ),
    EndpointType(
        name="metrics",
        description=(
            "Returns aggregated counts/metrics shown in dashboards. Not "
            "usually a target for record extraction."
        ),
        expected_fields=["count", "total", "metrics", "stats"],
    ),
    EndpointType(
        name="unknown",
        description=(
            "Endpoint whose purpose cannot be classified from the captured "
            "traffic alone. Use this when no other category fits."
        ),
        expected_fields=[],
    ),
)


def default_vocabulary() -> list[EndpointType]:
    """Return a fresh copy of the generic CRUD endpoint vocabulary.

    The list is fresh on every call so callers can mutate it without
    affecting other callers.
    """
    return list(_GENERIC_VOCABULARY)


def define_endpoint_type(
    *,
    name: str,
    description: str,
    expected_fields: list[str] | None = None,
) -> EndpointType:
    """Convenience constructor for a custom EndpointType.

    Identical to calling ``EndpointType(...)`` directly but keyword-only
    and with a default for ``expected_fields``.
    """
    return EndpointType(
        name=name,
        description=description,
        expected_fields=list(expected_fields or []),
    )


def merge_vocabularies(
    *vocabularies: list[EndpointType],
) -> list[EndpointType]:
    """Merge multiple vocabularies, with later names overriding earlier ones.

    Useful when extending the default vocabulary with site-specific types.
    """
    merged: dict[str, EndpointType] = {}
    for vocab in vocabularies:
        for ep in vocab:
            merged[ep.name] = ep
    return list(merged.values())


__all__ = [
    "default_vocabulary",
    "define_endpoint_type",
    "merge_vocabularies",
]
