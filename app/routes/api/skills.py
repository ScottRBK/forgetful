"""REST API endpoints for Skill operations.

Provides CRUD operations, semantic search, and import/export
for skills (procedural memory following the Agent Skills standard).
"""
import logging

from fastmcp import FastMCP
from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.exceptions import (
    NotFoundError,
    WritePluginRejectedError,
    WritePluginUnavailableError,
)
from app.middleware.auth import get_user_from_request
from app.models.skill_models import SkillCreate, SkillUpdate
from app.routes.api.list_pagination import parse_list_pagination
from app.routes.api.params import parse_path_int
from app.routes.api.write_guard import writes_enabled_only
from app.routes.write_plugin_responses import SkillDeleteResponse, SkillWriteResponse
from app.utils.bundle_validation import bundle_validation_message
from app.utils.validation_errors import validation_message

logger = logging.getLogger(__name__)


def register(mcp: FastMCP):
    """Register skill REST routes with FastMCP"""

    @mcp.custom_route("/api/v1/skills", methods=["POST"])
    @writes_enabled_only
    async def create_skill(request: Request) -> JSONResponse:
        """Create a new skill."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:skills")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            body = await request.json()
            skill_data = SkillCreate(**body)
        except ValidationError as e:
            return JSONResponse(
                {"error": validation_message(e, root=e.title)}, status_code=400,
            )

        try:
            write_result = await mcp.skill_service.create_skill(
                user_id=user.id,
                skill_data=skill_data,
            )
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        except NotFoundError as e:
            return JSONResponse({"error": str(e)}, status_code=404)

        response = SkillWriteResponse(
            **write_result.skill.model_dump(), plugin_warnings=write_result.plugin_warnings,
        )
        return JSONResponse(response.model_dump(mode="json"), status_code=201)

    @mcp.custom_route("/api/v1/skills", methods=["GET"])
    async def list_skills(request: Request) -> JSONResponse:
        """List skills with optional filtering.

        Query params:
            limit: Results per page (1-100, default 20)
            offset: Results to skip (default 0)
            project_id: Filter by project
            tags: Comma-separated tags (OR logic)
            importance_threshold: Minimum importance level
        """
        try:
            user = await get_user_from_request(request, mcp, required_scope="read:skills")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        params = request.query_params
        try:
            limit, offset = parse_list_pagination(params)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        project_id_str = params.get("project_id")
        tags_str = params.get("tags")
        importance_threshold_str = params.get("importance_threshold")

        project_id = None
        if project_id_str:
            try:
                project_id = int(project_id_str)
            except ValueError:
                return JSONResponse(
                    {"error": f"Invalid project_id: {project_id_str}. Must be an integer."},
                    status_code=400,
                )

        tags = [t.strip() for t in tags_str.split(",")] if tags_str else None

        importance_threshold = None
        if importance_threshold_str:
            try:
                importance_threshold = int(importance_threshold_str)
            except ValueError:
                msg = (
                    f"Invalid importance_threshold: "
                    f"{importance_threshold_str}. "
                    f"Must be an integer."
                )
                return JSONResponse(
                    {"error": msg},
                    status_code=400,
                )

        skills, total = await mcp.skill_service.list_skills_page(
            user_id=user.id,
            limit=limit,
            offset=offset,
            project_id=project_id,
            tags=tags,
            importance_threshold=importance_threshold,
        )

        return JSONResponse({
            "skills": [s.model_dump(mode="json") for s in skills],
            "total": total,
            "limit": limit,
            "offset": offset,
        })

    @mcp.custom_route("/api/v1/skills/search", methods=["GET"])
    async def search_skills(request: Request) -> JSONResponse:
        """Semantic search for skills.

        Query params:
            query: Search query string (required)
            k: Number of results (default: 5)
            project_id: Optional filter by project
        """
        try:
            user = await get_user_from_request(request, mcp, required_scope="read:skills")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        params = request.query_params
        query = params.get("query")
        if not query:
            return JSONResponse(
                {"error": "query parameter is required"},
                status_code=400,
            )

        k_str = params.get("k", "5")
        try:
            k = int(k_str)
        except ValueError:
            return JSONResponse(
                {"error": f"Invalid k: {k_str}. Must be an integer."},
                status_code=400,
            )

        project_id_str = params.get("project_id")
        project_id = None
        if project_id_str:
            try:
                project_id = int(project_id_str)
            except ValueError:
                return JSONResponse(
                    {"error": f"Invalid project_id: {project_id_str}. Must be an integer."},
                    status_code=400,
                )

        skills = await mcp.skill_service.search_skills(
            user_id=user.id,
            query=query,
            k=k,
            project_id=project_id,
        )

        return JSONResponse({
            "skills": [s.model_dump(mode="json") for s in skills],
            "query": query,
            "total": len(skills),
        })

    @mcp.custom_route("/api/v1/skills/{skill_id}", methods=["GET"])
    async def get_skill(request: Request) -> JSONResponse:
        """Get a single skill by ID."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="read:skills")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            skill_id = parse_path_int(request, "skill_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            skill = await mcp.skill_service.get_skill(
                user_id=user.id,
                skill_id=skill_id,
            )
        except NotFoundError:
            return JSONResponse({"error": "Skill not found"}, status_code=404)

        return JSONResponse(skill.model_dump(mode="json"))

    @mcp.custom_route("/api/v1/skills/{skill_id}", methods=["PUT"])
    @writes_enabled_only
    async def update_skill(request: Request) -> JSONResponse:
        """Update an existing skill."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:skills")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            skill_id = parse_path_int(request, "skill_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            body = await request.json()
            update_data = SkillUpdate(**body)
        except ValidationError as e:
            return JSONResponse(
                {"error": validation_message(e, root=e.title)}, status_code=400,
            )

        try:
            write_result = await mcp.skill_service.update_skill(
                user_id=user.id,
                skill_id=skill_id,
                skill_data=update_data,
            )
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        except NotFoundError:
            return JSONResponse({"error": "Skill not found"}, status_code=404)

        response = SkillWriteResponse(
            **write_result.skill.model_dump(), plugin_warnings=write_result.plugin_warnings,
        )
        return JSONResponse(response.model_dump(mode="json"))

    @mcp.custom_route("/api/v1/skills/{skill_id}", methods=["DELETE"])
    @writes_enabled_only
    async def delete_skill(request: Request) -> JSONResponse:
        """Delete a skill."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:skills")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            skill_id = parse_path_int(request, "skill_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            delete_result = await mcp.skill_service.delete_skill(
                user_id=user.id,
                skill_id=skill_id,
            )
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        except NotFoundError:
            return JSONResponse({"error": "Skill not found"}, status_code=404)

        if not delete_result.deleted:
            return JSONResponse({"error": "Skill not found"}, status_code=404)

        response = SkillDeleteResponse(
            success=True, plugin_warnings=delete_result.plugin_warnings,
        )
        return JSONResponse(response.model_dump(mode="json"))

    @mcp.custom_route("/api/v1/skills/import", methods=["POST"])
    @writes_enabled_only
    async def import_skill(request: Request) -> JSONResponse:
        """Import a skill from Agent Skills markdown format.

        Body:
            skill_md: Raw SKILL.md content with YAML frontmatter (required)
            project_id: Optional project association
            importance: Optional importance level (default: 7)
        """
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:skills")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            body = await request.json()
        except (ValueError, KeyError):
            return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

        skill_md = body.get("skill_md")
        if not skill_md:
            return JSONResponse(
                {"error": "skill_md field is required"},
                status_code=400,
            )

        project_id = body.get("project_id")
        importance = body.get("importance", 7)

        try:
            write_result = await mcp.skill_service.import_skill(
                user_id=user.id,
                skill_md_content=skill_md,
                project_id=project_id,
                importance=importance,
            )
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        except ValidationError as e:
            return JSONResponse(
                {"error": validation_message(e, root=e.title)}, status_code=400,
            )
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        except NotFoundError as e:
            return JSONResponse({"error": str(e)}, status_code=404)

        response = SkillWriteResponse(
            **write_result.skill.model_dump(), plugin_warnings=write_result.plugin_warnings,
        )
        return JSONResponse(response.model_dump(mode="json"), status_code=201)

    @mcp.custom_route("/api/v1/skills/{skill_id}/export", methods=["GET"])
    async def export_skill(request: Request) -> JSONResponse:
        """Export a skill to Agent Skills markdown format (SKILL.md)."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="read:skills")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            skill_id = parse_path_int(request, "skill_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            skill_md = await mcp.skill_service.export_skill(
                user_id=user.id,
                skill_id=skill_id,
            )
        except NotFoundError:
            return JSONResponse({"error": "Skill not found"}, status_code=404)

        return JSONResponse({"skill_md": skill_md})

    @mcp.custom_route("/api/v1/skills/bundle/import", methods=["POST"])
    @writes_enabled_only
    async def import_skill_bundle(request: Request) -> JSONResponse:
        """Import a versioned bundle; REST retains identity/ownership authorization."""
        from app.models.skill_bundle_models import SkillBundle

        try:
            user = await get_user_from_request(request, mcp, required_scope="write:skills")
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=401)
        except PermissionError as exc:
            return JSONResponse({"error": str(exc)}, status_code=403)
        try:
            body = await request.json()
            if not isinstance(body, dict) or set(body) - {"bundle", "project_id", "importance"}:
                raise ValueError("Expected bundle, optional project_id and importance")
            bundle = SkillBundle.model_validate(body.get("bundle"))
            result = await mcp.skill_service.import_skill_bundle(
                user.id, bundle, project_id=body.get("project_id"), importance=body.get("importance", 7),
            )
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        except (ValueError, ValidationError) as exc:
            return JSONResponse({"error": bundle_validation_message(exc) if isinstance(exc, ValidationError) else str(exc)}, status_code=400)
        except NotFoundError as exc:
            return JSONResponse({"error": str(exc)}, status_code=404)
        return JSONResponse(result.model_dump(mode="json"), status_code=201)

    @mcp.custom_route("/api/v1/skills/{skill_id}/bundle/export", methods=["POST"])
    async def export_skill_bundle(request: Request) -> JSONResponse:
        """Read-only export; optional explicit member selection does not persist."""
        from app.models.skill_bundle_models import SkillBundleMember

        try:
            user = await get_user_from_request(request, mcp, required_scope="read:skills")
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=401)
        except PermissionError as exc:
            return JSONResponse({"error": str(exc)}, status_code=403)
        try:
            body = await request.json()
            if not isinstance(body, dict) or set(body) - {"members"}:
                raise ValueError("Expected an object with optional members")
            members = body.get("members")
            if members is not None:
                if not isinstance(members, list):
                    raise ValueError("members must be a list")
                members = [SkillBundleMember.model_validate(member) for member in members]
            bundle = await mcp.skill_service.export_skill_bundle(
                user.id, parse_path_int(request, "skill_id"), members,
                allowed_kinds=frozenset({"document", "code_artifact", "file"}),
            )
        except (ValueError, ValidationError) as exc:
            return JSONResponse({"error": bundle_validation_message(exc) if isinstance(exc, ValidationError) else str(exc)}, status_code=400)
        except NotFoundError as exc:
            return JSONResponse({"error": str(exc)}, status_code=404)
        return JSONResponse(bundle.model_dump(mode="json"))

    # ---- Resource linking endpoints ----

    @mcp.custom_route("/api/v1/skills/{skill_id}/files", methods=["POST"])
    @writes_enabled_only
    async def link_skill_to_file(request: Request) -> JSONResponse:
        """Link a file to a skill."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:skills")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            skill_id = parse_path_int(request, "skill_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            body = await request.json()
            file_id = body["file_id"]
        except (ValueError, KeyError):
            return JSONResponse({"error": "file_id is required"}, status_code=400)

        try:
            result = await mcp.skill_service.link_skill_to_file(
                user_id=user.id,
                skill_id=skill_id,
                file_id=file_id,
            )
        except NotFoundError as e:
            return JSONResponse({"error": str(e)}, status_code=404)

        return JSONResponse(result)

    @mcp.custom_route("/api/v1/skills/{skill_id}/files/{file_id}", methods=["DELETE"])
    @writes_enabled_only
    async def unlink_skill_from_file(request: Request) -> JSONResponse:
        """Unlink a file from a skill."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:skills")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            skill_id = parse_path_int(request, "skill_id")
            file_id = parse_path_int(request, "file_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            result = await mcp.skill_service.unlink_skill_from_file(
                user_id=user.id,
                skill_id=skill_id,
                file_id=file_id,
            )
        except NotFoundError as e:
            return JSONResponse({"error": str(e)}, status_code=404)

        return JSONResponse(result)

    @mcp.custom_route("/api/v1/skills/{skill_id}/code-artifacts", methods=["POST"])
    @writes_enabled_only
    async def link_skill_to_code_artifact(request: Request) -> JSONResponse:
        """Link a code artifact to a skill."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:skills")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            skill_id = parse_path_int(request, "skill_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            body = await request.json()
            code_artifact_id = body["code_artifact_id"]
        except (ValueError, KeyError):
            return JSONResponse({"error": "code_artifact_id is required"}, status_code=400)

        try:
            result = await mcp.skill_service.link_skill_to_code_artifact(
                user_id=user.id,
                skill_id=skill_id,
                code_artifact_id=code_artifact_id,
            )
        except NotFoundError as e:
            return JSONResponse({"error": str(e)}, status_code=404)

        return JSONResponse(result)

    @mcp.custom_route(
        "/api/v1/skills/{skill_id}/code-artifacts/{code_artifact_id}",
        methods=["DELETE"],
    )
    @writes_enabled_only
    async def unlink_skill_from_code_artifact(request: Request) -> JSONResponse:
        """Unlink a code artifact from a skill."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:skills")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            skill_id = parse_path_int(request, "skill_id")
            code_artifact_id = parse_path_int(request, "code_artifact_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            result = await mcp.skill_service.unlink_skill_from_code_artifact(
                user_id=user.id,
                skill_id=skill_id,
                code_artifact_id=code_artifact_id,
            )
        except NotFoundError as e:
            return JSONResponse({"error": str(e)}, status_code=404)

        return JSONResponse(result)

    @mcp.custom_route("/api/v1/skills/{skill_id}/documents", methods=["POST"])
    @writes_enabled_only
    async def link_skill_to_document(request: Request) -> JSONResponse:
        """Link a document to a skill."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:skills")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            skill_id = parse_path_int(request, "skill_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            body = await request.json()
            document_id = body["document_id"]
        except (ValueError, KeyError):
            return JSONResponse({"error": "document_id is required"}, status_code=400)

        try:
            result = await mcp.skill_service.link_skill_to_document(
                user_id=user.id,
                skill_id=skill_id,
                document_id=document_id,
            )
        except NotFoundError as e:
            return JSONResponse({"error": str(e)}, status_code=404)

        return JSONResponse(result)

    @mcp.custom_route(
        "/api/v1/skills/{skill_id}/documents/{document_id}",
        methods=["DELETE"],
    )
    @writes_enabled_only
    async def unlink_skill_from_document(request: Request) -> JSONResponse:
        """Unlink a document from a skill."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:skills")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            skill_id = parse_path_int(request, "skill_id")
            document_id = parse_path_int(request, "document_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            result = await mcp.skill_service.unlink_skill_from_document(
                user_id=user.id,
                skill_id=skill_id,
                document_id=document_id,
            )
        except NotFoundError as e:
            return JSONResponse({"error": str(e)}, status_code=404)

        return JSONResponse(result)

    @mcp.custom_route("/api/v1/skills/{skill_id}/links", methods=["GET"])
    async def get_skill_links(request: Request) -> JSONResponse:
        """Get IDs of all content linked to a skill (reverse lookup)."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="read:skills")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            skill_id = parse_path_int(request, "skill_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            links = await mcp.skill_service.get_skill_links(
                user_id=user.id,
                skill_id=skill_id,
            )
        except NotFoundError:
            return JSONResponse({"error": "Skill not found"}, status_code=404)

        return JSONResponse({
            "memory_ids": links.memory_ids,
            "file_ids": links.file_ids,
            "code_artifact_ids": links.code_artifact_ids,
            "document_ids": links.document_ids,
            "total_count": (
                len(links.memory_ids) + len(links.file_ids)
                + len(links.code_artifact_ids) + len(links.document_ids)
            ),
        })
