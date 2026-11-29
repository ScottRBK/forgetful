"""Client-safe errors for portable bundle validation."""
from functools import wraps

from pydantic import ValidationError

from app.utils.validation_errors import validation_message


def bundle_validation_message(error: ValidationError) -> str:
    return validation_message(error, root="bundle")


def safe_bundle_validation(function):
    """Strip stored input values before errors cross a service/transport boundary."""
    @wraps(function)
    async def wrapped(*args, **kwargs):
        try:
            return await function(*args, **kwargs)
        except ValidationError as error:
            raise ValueError(bundle_validation_message(error)) from None
    return wrapped
