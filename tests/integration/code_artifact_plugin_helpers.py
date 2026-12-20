"""Shared builders for Code Artifact Plugin integration tests (not a test module)."""

from app.models.code_artifact_models import CodeArtifactCreate


def candidate(**changes) -> CodeArtifactCreate:
    base = {
        "title": "Helper function",
        "description": "A small helper",
        "code": "def helper():\n    return 1\n",
        "language": "python",
        "tags": [],
    }
    base.update(changes)
    return CodeArtifactCreate(**base)
