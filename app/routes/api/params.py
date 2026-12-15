"""Integer and boolean parsing for REST query and path parameters.

An invalid value raises ValueError with the same message for query and path parameters.
Routes return that message as HTTP 400.
"""
from collections.abc import Mapping
from typing import Any

from starlette.requests import Request


def _parse_int(name: str, raw: Any) -> int:
    try:
        return int(raw)
    except (ValueError, TypeError):
        raise ValueError(f"Invalid value for '{name}': must be an integer") from None


def parse_int_param(
    params: Mapping[str, Any], name: str, default: int | None = None,
) -> int | None:
    """Parse an optional integer query parameter; return default when it is absent.

    Raises:
        ValueError: If value is not a valid integer
    """
    raw = params.get(name)
    return default if raw is None else _parse_int(name, raw)


def parse_int_list_param(
    params: Mapping[str, Any],
    name: str,
    max_values: int,
) -> list[int] | None:
    """Parse an optional comma-separated integer query parameter.

    Absent returns None so the caller can decide whether the parameter is
    required. An empty or malformed value raises ValueError rather than being
    dropped, because treating a bad filter as absent would widen the result.

    A repeated parameter is combined in the order sent, rather than resolving
    to its first occurrence only, so ``?ids=1&ids=2,3`` means ``1,2,3`` and the
    value limit below applies to the combined list.

    Each value must be a possible id. The id columns are ``Integer`` on both
    backends, and the session routes already reject ids outside
    ``0 < id <= 2147483647`` before calling a service; the same bound is
    applied here so an oversized value is a validation error rather than a
    database driver overflow.

    Raises:
        ValueError: If a value is not an integer, the list is empty, it is too
            long, or a value is outside the possible id range
    """
    raw_values = None
    getlist = getattr(params, "getlist", None) or getattr(params, "get_list", None)
    if callable(getlist):
        raw_values = getlist(name)
    if raw_values:
        raw = ",".join(str(value) for value in raw_values)
    elif name in params:
        raw = params.get(name)
    else:
        return None
    values = [part.strip() for part in str(raw).split(",")]
    if not values or any(part == "" for part in values):
        raise ValueError(
            f"Invalid value for '{name}': must be a comma-separated list of integers",
        )
    try:
        parsed = [int(part) for part in values]
    except (ValueError, TypeError):
        raise ValueError(
            f"Invalid value for '{name}': must be a comma-separated list of integers",
        ) from None
    if len(parsed) > max_values:
        raise ValueError(f"{name} accepts at most {max_values} values")
    if any(not 0 < value <= 2147483647 for value in parsed):
        raise ValueError(f"Invalid value for '{name}': must be between 1 and 2147483647")
    return parsed


def parse_path_int(request: Request, name: str) -> int:
    """Parse a required integer path parameter.

    Raises:
        ValueError: If value is not a valid integer
    """
    return _parse_int(name, request.path_params[name])


def parse_bool_param(params: Mapping[str, Any], name: str, default: bool) -> bool:
    """Parse a boolean query parameter; return default when it is absent.

    Raises:
        ValueError: If value is not a valid boolean
    """
    raw = params.get(name)
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        normalized = raw.strip().lower()
        if normalized in ("true", "1"):
            return True
        if normalized in ("false", "0"):
            return False
    raise ValueError(
        f"Invalid value for '{name}': must be a boolean ('true' or 'false')",
    )
