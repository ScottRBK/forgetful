"""Shared builders for File Plugin integration tests (not a test module)."""

from app.models.file_models import FileCreate

PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg=="


def candidate(**changes):
    base = {"filename": "logo.png", "description": "Logo", "data": PNG, "mime_type": "image/png", "tags": []}
    return FileCreate(**(base | changes))
