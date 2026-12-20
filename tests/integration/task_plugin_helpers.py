"""Shared builders for Task Plugin integration tests (not a test module)."""

from app.models.plan_models import TaskCreate


def candidate(**changes) -> TaskCreate:
    base = {"title": "Write the thing", "plan_id": 1, "description": None}
    base.update(changes)
    return TaskCreate(**base)
