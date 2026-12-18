from typing import Protocol
from uuid import UUID

from app.models.plan_models import (
    Plan,
    PlanCreate,
    PlanStatus,
    PlanSummary,
    PlanUpdate,
)


class PlanRepository(Protocol):
    """Contract for Plan Repository operations."""

    async def create_plan(self, user_id: UUID, plan_data: PlanCreate) -> Plan: ...

    async def get_plan_by_id(self, user_id: UUID, plan_id: int) -> Plan | None: ...

    async def list_plans(
        self,
        user_id: UUID,
        project_id: int | None = None,
        status: PlanStatus | None = None,
        external_ref: str | None = None,
    ) -> list[PlanSummary]: ...

    async def list_plans_page(
        self,
        user_id: UUID,
        project_id: int | None = None,
        status: PlanStatus | None = None,
        external_ref: str | None = None,
        *,
        limit: int,
        offset: int,
    ) -> tuple[list[PlanSummary], int]:
        """Return a bounded summary page and the full matching count."""
        ...

    async def update_plan(
        self, user_id: UUID, plan_id: int, plan_data: PlanUpdate,
    ) -> Plan:
        """Apply a patch as a compare-and-swap on the current version.

        Implementations increment ``version`` by one on success and never
        write the caller-supplied token itself. A lost race raises
        ``ConflictError`` with ``error_code="version_conflict"``; a missing
        or foreign record raises ``NotFoundError``.
        """
        ...

    async def delete_plan(self, user_id: UUID, plan_id: int) -> bool: ...
