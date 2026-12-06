"""Independent content address from the wire definition; enumerate every determinant."""

from eaief.kernel.canonical import digest


def package_digest(package):
    wire = package.model_dump(mode="json")
    fields = (
        "tenant",
        "task",
        "stage",
        "destination",
        "egress_resource",
        "model_name",
        "purpose",
        "policy_revision",
        "sufficiency_report",
        "specification",
        "specification_origin",
        "conditions",
        "open_gaps",
        "conflicts",
        "items",
        "tokens",
        "classification",
        "omissions",
        "render_format",
        "strategies",
        "budget",
        "tokenizer",
        "as_of",
        "known_at",
        "pins_required",
        "pins_retained",
        "relevant_tokens",
        "cached_tokens",
        "output_schema",
    )
    return digest({k: wire[k] for k in fields if k in wire})
