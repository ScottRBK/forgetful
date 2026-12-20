"""E2E tests for Skill REST API endpoints.

Uses in-memory SQLite for test isolation.
Tests the /api/v1/skills endpoints.
"""
import base64

import pytest


class TestSkillAPIList:
    """Test GET /api/v1/skills endpoint."""

    @pytest.mark.asyncio
    async def test_list_skills_empty(self, http_client):
        """GET /api/v1/skills returns empty list initially."""
        response = await http_client.get("/api/v1/skills")
        assert response.status_code == 200
        data = response.json()
        assert data["skills"] == []
        assert data["total"] == 0

    @pytest.mark.asyncio
    async def test_list_skills_with_data(self, http_client):
        """GET /api/v1/skills returns created skills."""
        payload = {
            "name": "list-test-skill",
            "description": "A test skill for listing",
            "content": "# List Test\n\nSteps here.",
            "tags": ["test"],
            "importance": 7,
        }
        create_response = await http_client.post("/api/v1/skills", json=payload)
        assert create_response.status_code == 201

        response = await http_client.get("/api/v1/skills")
        assert response.status_code == 200
        data = response.json()
        assert len(data["skills"]) >= 1
        assert data["total"] >= 1

    @pytest.mark.asyncio
    async def test_list_skills_filter_by_tags(self, http_client):
        """GET /api/v1/skills filters by tags."""
        await http_client.post("/api/v1/skills", json={
            "name": "tagged-api-skill",
            "description": "Skill with special tag",
            "content": "Content for tagged skill.",
            "tags": ["special-api-tag"],
            "importance": 7,
        })

        response = await http_client.get("/api/v1/skills?tags=special-api-tag")
        assert response.status_code == 200
        data = response.json()
        assert len(data["skills"]) >= 1

    @pytest.mark.asyncio
    async def test_list_skills_invalid_project_id(self, http_client):
        """GET /api/v1/skills returns 400 for invalid project_id."""
        response = await http_client.get("/api/v1/skills?project_id=not_a_number")
        assert response.status_code == 400
        assert "Invalid project_id" in response.json()["error"]


class TestSkillAPICrud:
    """Test Skill CRUD operations."""

    @pytest.mark.asyncio
    async def test_create_skill_api(self, http_client):
        """POST /api/v1/skills creates a new skill."""
        payload = {
            "name": "api-create-skill",
            "description": "A skill created via REST API",
            "content": "# API Skill\n\n## Steps\n1. First step",
            "tags": ["api", "create"],
            "importance": 8,
        }
        response = await http_client.post("/api/v1/skills", json=payload)
        assert response.status_code == 201
        data = response.json()
        assert data["id"] > 0
        assert data["name"] == "api-create-skill"
        assert data["description"] == "A skill created via REST API"
        assert data["importance"] == 8

    @pytest.mark.asyncio
    async def test_create_skill_validation_error(self, http_client):
        """POST /api/v1/skills returns 400 for invalid data."""
        payload = {
            "name": "InvalidUpperCase",
            "description": "Should fail validation",
            "content": "Content",
        }
        response = await http_client.post("/api/v1/skills", json=payload)
        assert response.status_code == 400

    @pytest.mark.asyncio
    async def test_get_skill_api(self, http_client):
        """GET /api/v1/skills/{id} returns the skill."""
        create_response = await http_client.post("/api/v1/skills", json={
            "name": "get-api-skill",
            "description": "Testing get endpoint",
            "content": "Content for getting the skill.",
            "tags": ["test"],
            "importance": 7,
        })
        skill_id = create_response.json()["id"]

        response = await http_client.get(f"/api/v1/skills/{skill_id}")
        assert response.status_code == 200
        data = response.json()
        assert data["id"] == skill_id
        assert data["name"] == "get-api-skill"

    @pytest.mark.asyncio
    async def test_get_skill_not_found(self, http_client):
        """GET /api/v1/skills/{id} returns 404 for missing skill."""
        response = await http_client.get("/api/v1/skills/99999")
        assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_update_skill_api(self, http_client):
        """PUT /api/v1/skills/{id} updates the skill."""
        create_response = await http_client.post("/api/v1/skills", json={
            "name": "update-api-skill",
            "description": "Original description",
            "content": "Original content for the skill.",
            "tags": ["original"],
            "importance": 7,
        })
        skill_id = create_response.json()["id"]

        update_payload = {
            "description": "Updated description via API",
            "tags": ["updated"],
        }
        response = await http_client.put(f"/api/v1/skills/{skill_id}", json=update_payload)
        assert response.status_code == 200
        data = response.json()
        assert data["description"] == "Updated description via API"

    @pytest.mark.asyncio
    async def test_update_skill_not_found(self, http_client):
        """PUT /api/v1/skills/{id} returns 404 for missing skill."""
        response = await http_client.put("/api/v1/skills/99999", json={"description": "Test"})
        assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_delete_skill_api(self, http_client):
        """DELETE /api/v1/skills/{id} deletes the skill."""
        create_response = await http_client.post("/api/v1/skills", json={
            "name": "delete-api-skill",
            "description": "Will be deleted",
            "content": "Content that will be deleted.",
            "tags": ["delete"],
            "importance": 7,
        })
        skill_id = create_response.json()["id"]

        response = await http_client.delete(f"/api/v1/skills/{skill_id}")
        assert response.status_code == 200
        assert response.json()["success"] is True

        # Verify deleted
        get_response = await http_client.get(f"/api/v1/skills/{skill_id}")
        assert get_response.status_code == 404

    @pytest.mark.asyncio
    async def test_delete_skill_not_found(self, http_client):
        """DELETE /api/v1/skills/{id} returns 404 for missing skill."""
        response = await http_client.delete("/api/v1/skills/99999")
        assert response.status_code == 404


class TestSkillAPISearch:
    """Test GET /api/v1/skills/search endpoint."""

    @pytest.mark.asyncio
    async def test_search_skills_api(self, http_client):
        """GET /api/v1/skills/search returns matching skills."""
        await http_client.post("/api/v1/skills", json={
            "name": "search-api-deploy",
            "description": "Deploy application to production using Docker containers",
            "content": "# Deploy\n\n## Steps\n1. Build image\n2. Push to registry",
            "tags": ["deployment"],
            "importance": 8,
        })

        response = await http_client.get("/api/v1/skills/search?query=deploy+docker+production")
        assert response.status_code == 200
        data = response.json()
        assert "skills" in data
        assert "total" in data
        assert len(data["skills"]) >= 1

    @pytest.mark.asyncio
    async def test_search_skills_missing_query(self, http_client):
        """GET /api/v1/skills/search returns 400 without query param."""
        response = await http_client.get("/api/v1/skills/search")
        assert response.status_code == 400
        assert "query" in response.json()["error"].lower()


class TestSkillAPIImportExport:
    """Test import/export endpoints."""

    @pytest.mark.asyncio
    async def test_import_skill_api(self, http_client):
        """POST /api/v1/skills/import creates skill from SKILL.md format."""
        skill_md = """---
name: api-imported-skill
description: Imported via REST API
license: MIT
allowed-tools:
  - Read
  - Grep
metadata:
  author: Scott
  version: 1
  labels: [normal, "*person"]
  note: |-
    *person is literal text here.
---

# API Imported Skill

* Keep **Markdown** and *person as text.
"""
        response = await http_client.post("/api/v1/skills/import", json={
            "skill_md": skill_md,
            "importance": 8,
        })
        assert response.status_code == 201
        data = response.json()
        assert data["name"] == "api-imported-skill"
        assert data["description"] == "Imported via REST API"
        assert data["license"] == "MIT"
        assert data["importance"] == 8

        read_back = await http_client.get(f"/api/v1/skills/{data['id']}")
        assert read_back.status_code == 200
        assert read_back.json()["metadata"] == {
            "author": "Scott",
            "version": 1,
            "labels": ["normal", "*person"],
            "note": "*person is literal text here.",
        }
        assert read_back.json()["content"] == (
            "# API Imported Skill\n\n* Keep **Markdown** and *person as text."
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("frontmatter", [
        pytest.param(
            "name: alias-skill\n"
            "description: A bounded YAML reference example\n"
            "metadata:\n"
            "  pair: &pair [hello, hello]\n"
            "  repeated: [*pair, *pair]\n",
            id="nested-metadata",
        ),
        pytest.param(
            "name: &name alias-skill\n"
            "description: *name\n",
            id="outside-metadata",
        ),
        pytest.param(
            "name: alias-skill\n"
            "description: A YAML merge reference\n"
            "metadata:\n"
            "  original: &original {author: Scott}\n"
            "  copy:\n"
            "    <<: *original\n",
            id="merge-reference",
        ),
    ])
    async def test_import_skill_rejects_yaml_alias_without_saving(self, http_client, frontmatter):
        """Reject YAML references anywhere in frontmatter before persisting a skill."""
        skill_md = f"---\n{frontmatter}---\n# Alias skill\n"

        response = await http_client.post(
            "/api/v1/skills/import", json={"skill_md": skill_md},
        )

        assert response.status_code == 400
        assert response.json()["error"] == (
            "YAML references are not supported in skill frontmatter. "
            "Write the values directly instead."
        )
        listing = await http_client.get("/api/v1/skills")
        assert listing.status_code == 200
        assert listing.json()["skills"] == []
        assert listing.json()["total"] == 0

    @pytest.mark.asyncio
    async def test_export_skill_api(self, http_client):
        """GET /api/v1/skills/{id}/export returns SKILL.md format."""
        create_response = await http_client.post("/api/v1/skills", json={
            "name": "api-export-skill",
            "description": "Skill for export via API",
            "content": "# Export\n\n## Steps\n1. Export step",
            "license": "Apache-2.0",
            "tags": ["export"],
            "importance": 7,
        })
        skill_id = create_response.json()["id"]

        response = await http_client.get(f"/api/v1/skills/{skill_id}/export")
        assert response.status_code == 200
        data = response.json()
        assert "skill_md" in data
        skill_md = data["skill_md"]
        assert "---" in skill_md
        assert "name: api-export-skill" in skill_md
        assert "# Export" in skill_md

    @pytest.mark.asyncio
    async def test_export_skill_not_found(self, http_client):
        """GET /api/v1/skills/{id}/export returns 404 for missing skill."""
        response = await http_client.get("/api/v1/skills/99999/export")
        assert response.status_code == 404


class TestSkillResourceLinking:
    """Test skill resource linking REST API endpoints."""

    async def _create_skill(self, http_client):
        """Helper to create a skill and return its ID."""
        payload = {
            "name": "link-test-skill",
            "description": "A skill for testing resource linking",
            "content": "# Link Test\n\nSteps here.",
            "tags": ["link-test"],
            "importance": 7,
        }
        response = await http_client.post("/api/v1/skills", json=payload)
        assert response.status_code == 201
        return response.json()["id"]

    async def _create_file(self, http_client):
        """Helper to create a file and return its ID."""
        payload = {
            "filename": "skill-link-test.txt",
            "description": "File for skill linking test",
            "data": base64.b64encode(b"test content").decode("utf-8"),
            "mime_type": "text/plain",
        }
        response = await http_client.post("/api/v1/files", json=payload)
        assert response.status_code == 201
        return response.json()["id"]

    async def _create_code_artifact(self, http_client):
        """Helper to create a code artifact and return its ID."""
        payload = {
            "title": "Skill Link Test Artifact",
            "description": "Code artifact for skill linking test",
            "code": "def test(): pass",
            "language": "python",
            "tags": ["test"],
        }
        response = await http_client.post(
            "/api/v1/code-artifacts", json=payload,
        )
        assert response.status_code == 201
        return response.json()["id"]

    async def _create_document(self, http_client):
        """Helper to create a document and return its ID."""
        payload = {
            "title": "Skill Link Test Document",
            "description": "Document for skill linking test",
            "content": "This is a test document for skill linking.",
            "document_type": "analysis",
            "tags": ["test"],
        }
        response = await http_client.post("/api/v1/documents", json=payload)
        assert response.status_code == 201
        return response.json()["id"]

    @pytest.mark.asyncio
    async def test_link_skill_to_file(self, http_client):
        """POST /api/v1/skills/{id}/files links a file to a skill."""
        skill_id = await self._create_skill(http_client)
        file_id = await self._create_file(http_client)

        response = await http_client.post(
            f"/api/v1/skills/{skill_id}/files",
            json={"file_id": file_id},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["skill_id"] == skill_id
        assert data["file_id"] == file_id
        assert data["linked"] is True

    @pytest.mark.asyncio
    async def test_unlink_skill_from_file(self, http_client):
        """DELETE /api/v1/skills/{id}/files/{file_id} unlinks a file."""
        skill_id = await self._create_skill(http_client)
        file_id = await self._create_file(http_client)

        await http_client.post(
            f"/api/v1/skills/{skill_id}/files",
            json={"file_id": file_id},
        )

        response = await http_client.delete(
            f"/api/v1/skills/{skill_id}/files/{file_id}",
        )
        assert response.status_code == 200
        data = response.json()
        assert data["unlinked"] is True

    @pytest.mark.asyncio
    async def test_link_skill_to_code_artifact(self, http_client):
        """POST /api/v1/skills/{id}/code-artifacts links a code artifact."""
        skill_id = await self._create_skill(http_client)
        ca_id = await self._create_code_artifact(http_client)

        response = await http_client.post(
            f"/api/v1/skills/{skill_id}/code-artifacts",
            json={"code_artifact_id": ca_id},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["skill_id"] == skill_id
        assert data["code_artifact_id"] == ca_id
        assert data["linked"] is True

    @pytest.mark.asyncio
    async def test_unlink_skill_from_code_artifact(self, http_client):
        """DELETE /api/v1/skills/{id}/code-artifacts/{ca_id} unlinks."""
        skill_id = await self._create_skill(http_client)
        ca_id = await self._create_code_artifact(http_client)

        await http_client.post(
            f"/api/v1/skills/{skill_id}/code-artifacts",
            json={"code_artifact_id": ca_id},
        )

        response = await http_client.delete(
            f"/api/v1/skills/{skill_id}/code-artifacts/{ca_id}",
        )
        assert response.status_code == 200
        data = response.json()
        assert data["unlinked"] is True

    @pytest.mark.asyncio
    async def test_link_skill_to_document(self, http_client):
        """POST /api/v1/skills/{id}/documents links a document."""
        skill_id = await self._create_skill(http_client)
        doc_id = await self._create_document(http_client)

        response = await http_client.post(
            f"/api/v1/skills/{skill_id}/documents",
            json={"document_id": doc_id},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["skill_id"] == skill_id
        assert data["document_id"] == doc_id
        assert data["linked"] is True

    @pytest.mark.asyncio
    async def test_unlink_skill_from_document(self, http_client):
        """DELETE /api/v1/skills/{id}/documents/{doc_id} unlinks."""
        skill_id = await self._create_skill(http_client)
        doc_id = await self._create_document(http_client)

        await http_client.post(
            f"/api/v1/skills/{skill_id}/documents",
            json={"document_id": doc_id},
        )

        response = await http_client.delete(
            f"/api/v1/skills/{skill_id}/documents/{doc_id}",
        )
        assert response.status_code == 200
        data = response.json()
        assert data["unlinked"] is True

    @pytest.mark.asyncio
    async def test_link_skill_not_found(self, http_client):
        """POST /api/v1/skills/{id}/files returns 404 for missing skill."""
        response = await http_client.post(
            "/api/v1/skills/99999/files",
            json={"file_id": 1},
        )
        assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_duplicate_link_idempotent(self, http_client):
        """Bug #1: Linking same file twice should succeed (idempotent)."""
        skill_id = await self._create_skill(http_client)
        file_id = await self._create_file(http_client)

        resp1 = await http_client.post(
            f"/api/v1/skills/{skill_id}/files",
            json={"file_id": file_id},
        )
        assert resp1.status_code == 200

        resp2 = await http_client.post(
            f"/api/v1/skills/{skill_id}/files",
            json={"file_id": file_id},
        )
        assert resp2.status_code == 200
        assert resp2.json()["linked"] is True

    @pytest.mark.asyncio
    async def test_unlink_nonexistent_returns_false(self, http_client):
        """Bug #2: Unlinking non-existent link returns unlinked=False."""
        skill_id = await self._create_skill(http_client)

        response = await http_client.delete(
            f"/api/v1/skills/{skill_id}/files/99999",
        )
        assert response.status_code == 200
        assert response.json()["unlinked"] is False


class TestSkillBugRegressions:
    """Regression tests for bugs found in exploratory testing."""

    @pytest.mark.asyncio
    async def test_export_includes_tags(self, http_client):
        """Bug #3: Exported SKILL.md should contain tags."""
        create_response = await http_client.post("/api/v1/skills", json={
            "name": "export-tag-bug",
            "description": "Regression test for export tags",
            "content": "# Content",
            "tags": ["alpha", "beta"],
            "importance": 7,
        })
        skill_id = create_response.json()["id"]

        export_response = await http_client.get(
            f"/api/v1/skills/{skill_id}/export",
        )
        assert export_response.status_code == 200
        skill_md = export_response.json()["skill_md"]
        assert "tags:" in skill_md
        assert "- alpha" in skill_md
        assert "- beta" in skill_md

    @pytest.mark.asyncio
    async def test_import_export_roundtrip_preserves_tags(self, http_client):
        """Bug #3: Tags survive export→import roundtrip."""
        create_response = await http_client.post("/api/v1/skills", json={
            "name": "roundtrip-tag-bug",
            "description": "Roundtrip tags regression",
            "content": "# Content",
            "tags": ["one", "two"],
            "importance": 7,
        })
        skill_id = create_response.json()["id"]

        export_response = await http_client.get(
            f"/api/v1/skills/{skill_id}/export",
        )
        skill_md = export_response.json()["skill_md"]

        # Delete original so re-import doesn't hit name uniqueness
        await http_client.delete(f"/api/v1/skills/{skill_id}")

        import_response = await http_client.post(
            "/api/v1/skills/import",
            json={"skill_md": skill_md, "importance": 7},
        )
        assert import_response.status_code == 201
        reimported = import_response.json()
        assert reimported["tags"] == ["one", "two"]

    @pytest.mark.asyncio
    async def test_duplicate_skill_name_rejected(self, http_client):
        """Bug #4: Creating two skills with the same name returns 400."""
        payload = {
            "name": "unique-name-bug",
            "description": "First skill",
            "content": "# First",
            "tags": [],
            "importance": 7,
        }
        resp1 = await http_client.post("/api/v1/skills", json=payload)
        assert resp1.status_code == 201

        payload["description"] = "Second skill, same name"
        resp2 = await http_client.post("/api/v1/skills", json=payload)
        assert resp2.status_code == 400
        assert "already exists" in resp2.json()["error"]


class TestSkillAPILinks:
    """Test skill link reverse-lookup endpoint (issue #51)."""

    @pytest.mark.asyncio
    async def test_get_skill_links(self, http_client):
        """GET /api/v1/skills/{id}/links returns linked content IDs."""
        create_response = await http_client.post("/api/v1/skills", json={
            "name": "api-links-skill",
            "description": "Skill for REST link lookup",
            "content": "# Content",
            "tags": [],
            "importance": 7,
        })
        skill_id = create_response.json()["id"]

        doc_response = await http_client.post("/api/v1/documents", json={
            "title": "API Links Document",
            "description": "Document for REST link lookup",
            "content": "Reference content for the skill link test.",
        })
        document_id = doc_response.json()["id"]

        link_response = await http_client.post(
            f"/api/v1/skills/{skill_id}/documents",
            json={"document_id": document_id},
        )
        assert link_response.status_code == 200

        response = await http_client.get(f"/api/v1/skills/{skill_id}/links")
        assert response.status_code == 200
        data = response.json()
        assert data["document_ids"] == [document_id]
        assert data["memory_ids"] == []
        assert data["file_ids"] == []
        assert data["code_artifact_ids"] == []
        assert data["total_count"] == 1

    @pytest.mark.asyncio
    async def test_get_skill_links_not_found(self, http_client):
        """GET /api/v1/skills/{id}/links returns 404 for non-existent skill."""
        response = await http_client.get("/api/v1/skills/999999/links")
        assert response.status_code == 404


class TestSkillAPILengthErrors:
    """A client cannot count characters, so a too-long string error states its length."""

    @pytest.mark.asyncio
    async def test_create_skill_long_content_error_states_its_length(self, http_client):
        from app.config.settings import settings

        limit = settings.SKILL_CONTENT_MAX_LENGTH
        response = await http_client.post("/api/v1/skills", json={
            "name": "long-skill", "description": "Too long",
            "content": "x" * (limit + 3), "importance": 7,
        })

        assert response.status_code == 400
        assert response.json()["error"] == (
            f"content: String should have at most {limit} characters (got {limit + 3})"
        )

    @pytest.mark.asyncio
    async def test_import_skill_long_description_error_states_its_length(self, http_client):
        from app.config.settings import settings

        limit = settings.SKILL_DESCRIPTION_MAX_LENGTH
        skill_md = f"---\nname: long-import\ndescription: {'d' * (limit + 5)}\n---\n# Steps\n"

        response = await http_client.post(
            "/api/v1/skills/import", json={"skill_md": skill_md},
        )

        assert response.status_code == 400
        assert response.json()["error"] == (
            f"description: String should have at most {limit} characters (got {limit + 5})"
        )
