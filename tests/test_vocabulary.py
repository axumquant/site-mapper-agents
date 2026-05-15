"""Tests for the vocabulary module."""

from __future__ import annotations

from site_mapper_agents import (
    EndpointType,
    default_vocabulary,
    define_endpoint_type,
    merge_vocabularies,
)


def test_default_vocabulary_loads() -> None:
    vocab = default_vocabulary()
    assert len(vocab) > 0
    assert all(isinstance(ep, EndpointType) for ep in vocab)


def test_default_vocabulary_includes_unknown_fallback() -> None:
    names = {ep.name for ep in default_vocabulary()}
    assert "unknown" in names


def test_default_vocabulary_includes_generic_crud_types() -> None:
    names = {ep.name for ep in default_vocabulary()}
    expected = {"list_records", "detail_view", "search", "create_record"}
    assert expected.issubset(names), f"Missing: {expected - names}"


def test_default_vocabulary_returns_fresh_list_each_call() -> None:
    a = default_vocabulary()
    b = default_vocabulary()
    a.append(define_endpoint_type(name="weird", description="x"))
    assert len(b) == len(a) - 1, "Mutating one copy must not affect another"


def test_define_endpoint_type_constructs_valid_endpoint() -> None:
    ep = define_endpoint_type(
        name="my_custom",
        description="A custom endpoint type",
        expected_fields=["foo", "bar"],
    )
    assert ep.name == "my_custom"
    assert ep.description == "A custom endpoint type"
    assert ep.expected_fields == ["foo", "bar"]


def test_define_endpoint_type_defaults_expected_fields_to_empty() -> None:
    ep = define_endpoint_type(name="x", description="d")
    assert ep.expected_fields == []


def test_merge_vocabularies_concatenates_unique_names() -> None:
    a = [define_endpoint_type(name="one", description="d")]
    b = [define_endpoint_type(name="two", description="d")]
    merged = merge_vocabularies(a, b)
    names = [ep.name for ep in merged]
    assert names == ["one", "two"]


def test_merge_vocabularies_later_overrides_earlier() -> None:
    a = [define_endpoint_type(name="one", description="from-a")]
    b = [define_endpoint_type(name="one", description="from-b")]
    merged = merge_vocabularies(a, b)
    assert len(merged) == 1
    assert merged[0].description == "from-b"


def test_merge_default_with_custom_keeps_default_entries() -> None:
    custom = [define_endpoint_type(name="claim_status", description="claim")]
    merged = merge_vocabularies(default_vocabulary(), custom)
    names = {ep.name for ep in merged}
    assert "claim_status" in names
    assert "list_records" in names
    assert "unknown" in names


def test_endpoint_type_is_frozen() -> None:
    ep = define_endpoint_type(name="x", description="d")
    import pydantic
    try:
        ep.name = "y"
    except (pydantic.ValidationError, TypeError, AttributeError):
        return
    raise AssertionError("EndpointType should be frozen / immutable")
