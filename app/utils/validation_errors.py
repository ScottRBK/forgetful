"""Validation error details that a client can act on."""
from typing import Any

from pydantic import ValidationError


def validation_errors(
    error: ValidationError, *, include_input: bool = True, **options: Any,
) -> list[dict[str, Any]]:
    """Return ``error.errors(...)``; each too-long string message states its length.

    A client cannot count characters reliably. The length is measured before the input
    is removed, so routes that hide input still state it.
    """
    items = error.errors(include_input=True, **options)
    for item in items:
        if item["type"] == "string_too_long" and isinstance(item["input"], str):
            item["msg"] = f"{item['msg']} (got {len(item['input'])})"
        if not include_input:
            del item["input"]
    return items


def validation_message(error: ValidationError, root: str) -> str:
    """Join each error location and message, without input.

    ``root`` names an error at the top level, which has an empty location.
    """
    items = validation_errors(
        error, include_input=False, include_url=False, include_context=False,
    )
    return "; ".join(
        f"{'.'.join(str(part) for part in item['loc']) or root}: {item['msg']}"
        for item in items
    )
