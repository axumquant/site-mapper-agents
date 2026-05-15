"""custom_vocabulary.py — define your own endpoint vocabulary.

The default vocabulary handles generic CRUD shapes. For niche-vertical
sites, define domain-specific endpoint types so the LLM has the right
language to classify with.

Run::

    python examples/custom_vocabulary.py
"""

from __future__ import annotations

from site_mapper_agents import (
    Architect,
    default_vocabulary,
    define_endpoint_type,
    merge_vocabularies,
)


def build_invoicing_vocabulary() -> list:
    """Add invoicing-specific endpoint types on top of the default vocab."""
    custom = [
        define_endpoint_type(
            name="invoice_list",
            description=(
                "Returns invoices owned by the current customer, with "
                "amounts, status, and due dates."
            ),
            expected_fields=[
                "invoice_id",
                "amount_due",
                "status",
                "due_date",
            ],
        ),
        define_endpoint_type(
            name="invoice_pdf_download",
            description=(
                "Streams a generated invoice PDF. Response is binary, "
                "not JSON — typically classified into here when the "
                "response has no parseable body but the URL pattern "
                "ends in '/pdf'."
            ),
            expected_fields=[],
        ),
        define_endpoint_type(
            name="payment_history",
            description=(
                "Returns historical payments against invoices, with "
                "transaction ids and timestamps."
            ),
            expected_fields=[
                "transaction_id",
                "invoice_id",
                "amount_paid",
                "paid_at",
            ],
        ),
    ]
    return merge_vocabularies(default_vocabulary(), custom)


def main() -> None:
    vocab = build_invoicing_vocabulary()

    print(f"Total vocabulary size: {len(vocab)}")
    for ep in vocab:
        marker = "[custom]" if ep.name.startswith("invoice") or ep.name == "payment_history" else "[default]"
        print(f"  {marker} {ep.name}: {ep.description[:80]}")

    architect = Architect(vocabulary=vocab)
    print()
    print(f"Architect built with vocabulary of {len(architect.vocabulary)} types.")


if __name__ == "__main__":
    main()
