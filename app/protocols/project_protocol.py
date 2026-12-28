from typing import Protocol
from uuid import UUID

from app.models.graph_models import GraphProjectionEntry
from app.models.project_models import (
    Project,
    ProjectCreate,
    ProjectStatus,
    ProjectSummary,
    ProjectUpdate,
)


class ProjectRepository(Protocol):
    """Contract for Project Repository operations

    Defines the interface that project repository implementations must follow.
    Enables dependency inversion - service layer depends on this protocol,
    not concrete repository implementations.
    """

    async def list_projects(
        self,
        user_id: UUID,
        status: ProjectStatus | None = None,
        repo_name: str | None = None,
        name: str | None = None,
    ) -> list[ProjectSummary]:
        """List projects with optional filtering

        Args:
            user_id: User ID for RLS (row-level security)
            status: Optional filter by project status (active/archived/completed)
            repo_name: Match equivalent repository addresses or literal identifiers
            name: Optional filter by project name (case-insensitive partial match)

        Returns:
            List of ProjectSummary objects matching filters
        """
        ...

    async def list_projects_page(
        self,
        user_id: UUID,
        status: ProjectStatus | None = None,
        repo_name: str | None = None,
        name: str | None = None,
        *,
        limit: int,
        offset: int,
    ) -> tuple[list[ProjectSummary], int]:
        """Return a bounded summary page and the full matching count."""
        ...

    async def list_graph_entries(
        self,
        user_id: UUID,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> tuple[list[GraphProjectionEntry], int]:
        """Narrow project rows (id, name) for the compact projection.

        Same user predicate and created_at-desc ordering as
        ``list_projects``, without loading each project's memories.
        ``limit=None`` returns every project. Returns (entries,
        total_count).
        """
        ...

    async def get_project_by_id(self, user_id: UUID, project_id: int) -> Project | None:
        """Get single project by ID

        Args:
            user_id: User ID for RLS
            project_id: Project ID to retrieve

        Returns:
            Project if found, None otherwise
        """
        ...

    async def create_project(
        self, user_id: UUID, project_data: ProjectCreate,
    ) -> Project:
        """Create new project

        Args:
            user_id: User ID for RLS
            project_data: Project creation data

        Returns:
            Created Project with generated ID and timestamps
        """
        ...

    async def update_project(
        self, user_id: UUID, project_id: int, project_data: ProjectUpdate,
    ) -> Project:
        """Update existing project

        Args:
            user_id: User ID for RLS
            project_id: Project ID to update
            project_data: Project update data (PATCH semantics)

        Returns:
            Updated Project

        Raises:
            NotFoundError: If project doesn't exist
        """
        ...

    async def delete_project(self, user_id: UUID, project_id: int) -> bool:
        """Delete project

        Removes project metadata. Linked memories, code artifacts, and documents
        are preserved (associations removed, entities remain).

        Args:
            user_id: User ID for RLS
            project_id: Project ID to delete

        Returns:
            True if deleted, False if not found
        """
        ...
