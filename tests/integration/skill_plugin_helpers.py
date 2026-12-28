"""Shared builders for Skill Plugin integration tests (not a test module)."""

from app.models.skill_models import SkillCreate


def candidate(**changes) -> SkillCreate:
    base = {
        "name": "code-review",
        "description": "Systematic code review process",
        "content": "# Code review\n\n1. Read the diff.\n",
        "tags": [],
        "importance": 7,
    }
    base.update(changes)
    return SkillCreate(**base)
