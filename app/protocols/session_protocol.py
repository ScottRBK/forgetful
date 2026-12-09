"""Atomic operations for user-owned ACP sessions."""

from typing import Protocol
from uuid import UUID

from app.models.session_models import (
    RecordQuery,
    SessionAppend,
    SessionCreate,
    SessionListQuery,
    SessionUpdate,
)


class SessionRepository(Protocol):
    async def create(self, owner: UUID, data: SessionCreate) -> dict: ...
    async def get(self, owner: UUID, session_id: int) -> dict: ...
    async def list_sessions(self, owner: UUID, query: SessionListQuery) -> dict: ...
    async def update(self, owner: UUID, session_id: int, data: SessionUpdate) -> dict: ...
    async def delete(self, owner: UUID, session_id: int) -> None: ...
    async def append(self, owner: UUID, session_id: int, data: SessionAppend) -> dict: ...
    async def record_page(
        self,
        owner: UUID,
        session_id: int,
        query: RecordQuery,
        after: int | None,
        *,
        through: int | None = None,
        row_limit: int | None = None,
    ) -> tuple[list[dict], bool]: ...
