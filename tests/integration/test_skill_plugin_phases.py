"""Skill Plugin phases through SkillService and isolated SQLite."""

import asyncio
import uuid

import pytest
from skill_plugin_helpers import candidate

from app.exceptions import WritePluginRejectedError, WritePluginUnavailableError
from app.models.skill_models import Skill, SkillCreate, SkillUpdate
from app.models.write_plugin_models import (
    PluginWarning,
    SkillDeletedRequest,
    SkillDeleteSubmission,
    SkillSavedRequest,
    SkillWriteRequest,
    WriteDecision,
)
from app.protocols.write_plugin_protocol import SkillPlugin
from app.services.skill_service import SkillService
from app.services.skill_write_plugin_service import SkillWritePluginService

_USER = uuid.uuid4()


def _decider(decision):
    async def handler(request):
        return decision

    return handler


def _raiser():
    async def handler(request):
        raise RuntimeError("SECRET")

    return handler


def _service(handler, mode="enforce", timeout_seconds=5.0, phase="before_save"):
    return SkillWritePluginService(
        SkillPlugin(**{phase: {"create": handler, "update": handler, "delete": handler}}),
        mode=mode, timeout_seconds=timeout_seconds,
    )


def _write_request(operation="create", tags=()):
    return SkillWriteRequest(
        operation=operation, user_id=_USER, submitted=candidate(),
        previous=None, proposed=candidate(tags=list(tags)),
    )


def _skill(tags=()) -> Skill:
    return Skill(**candidate(tags=list(tags)).model_dump(), id=1)


def _saved_request(tags=()):
    return SkillSavedRequest(
        operation="create", user_id=_USER, saved=_skill(tags), previous=None,
    )


def _deleted_request(tags=()):
    return SkillDeletedRequest(
        user_id=_USER, deleted_skill_id=1, previous=_skill(tags),
    )


# --- registration -----------------------------------------------------------


def test_registration_freezes_the_mapping_and_rejects_bad_operations():
    handlers = {"create": _decider(WriteDecision(outcome="allow"))}
    plugin = SkillPlugin(before_save=handlers)
    handlers["bogus"] = handlers["create"]
    assert "bogus" not in plugin.before_save
    with pytest.raises(ValueError, match="unsupported skill operation"):
        SkillPlugin(before_save={"bogus": handlers["create"]})


def test_registration_requires_async_handlers():
    def sync_handler(request):
        return WriteDecision(outcome="allow")

    with pytest.raises(ValueError, match="must be async"):
        SkillPlugin(before_save={"create": sync_handler})


def test_registration_rejects_wrong_arity():
    async def two_args(request, extra):
        return WriteDecision(outcome="allow")

    with pytest.raises(ValueError, match="one context argument"):
        SkillPlugin(before_save={"create": two_args})


# --- reject / warn / allow --------------------------------------------------


async def test_reject_raises_in_enforce_mode():
    service = _service(_decider(WriteDecision(outcome="reject", message="Nope")))
    with pytest.raises(WritePluginRejectedError, match="Nope"):
        await service.before_save(_write_request())


async def test_reject_downgrades_to_warning_in_warn_mode():
    service = _service(
        _decider(WriteDecision(outcome="reject", message="Nope")), mode="warn",
    )
    warnings = await service.before_save(_write_request())
    assert [(w.outcome, w.message) for w in warnings] == [("warn", "Nope")]


async def test_warn_returns_warning_in_both_modes():
    for mode in ("warn", "enforce"):
        service = _service(
            _decider(WriteDecision(outcome="warn", message="Careful", code="c1")), mode=mode,
        )
        warnings = await service.before_save(_write_request())
        assert warnings[0].code == "c1"


async def test_allow_returns_no_warnings():
    service = _service(_decider(WriteDecision(outcome="allow")))
    assert await service.before_save(_write_request()) == []


async def test_registered_operation_is_enforced():
    service = _service(_decider(WriteDecision(outcome="reject", message="Nope")))
    request = SkillWriteRequest(
        operation="delete", user_id=_USER,
        submitted=SkillDeleteSubmission(skill_id=1),
        previous=None, proposed=None,
    )
    # registered, so it is enforced
    with pytest.raises(WritePluginRejectedError):
        await service.before_save(request)


async def test_unregistered_operation_runs_without_warnings(skill_store):
    repo, user_id, bus = skill_store
    calls = []

    async def before(request):
        calls.append(request)
        return WriteDecision(outcome="allow")

    service = SkillService(
        repo, event_bus=bus,
        write_plugin=SkillWritePluginService(
            SkillPlugin(before_save={"create": before}),
        ),
    )
    created = await service.create_skill(user_id, candidate())
    updated = await service.update_skill(
        user_id, created.skill.id, SkillUpdate(description="Changed"),
    )
    assert updated.plugin_warnings == []
    assert len(calls) == 1
    assert calls[0].operation == "create"


# --- unavailable / timeout --------------------------------------------------


async def test_handler_error_is_unavailable_in_enforce_mode():
    service = _service(_raiser())
    with pytest.raises(WritePluginUnavailableError, match="Skill Write Plugin unavailable"):
        await service.before_save(_write_request())


async def test_handler_error_becomes_warning_in_warn_mode():
    warnings = await _service(_raiser(), mode="warn").before_save(_write_request())
    assert warnings[0].code == "WRITE_PLUGIN_UNAVAILABLE"


async def test_handler_timeout_counts_as_unavailable():
    async def slow(request):
        await asyncio.sleep(5)
        return WriteDecision(outcome="allow")

    service = _service(slow, timeout_seconds=0.01)
    with pytest.raises(WritePluginUnavailableError):
        await service.before_save(_write_request())


async def test_after_save_failure_stays_advisory():
    service = _service(_raiser(), phase="after_save")
    warnings = await service.after_save(_saved_request())
    assert warnings[0].code == "SKILL_PLUGIN_AFTER_SAVE_UNAVAILABLE"


async def test_after_save_delete_message_differs():
    service = _service(_raiser(), phase="after_save")
    warnings = await service.after_save(_deleted_request())
    assert "deleted" in warnings[0].message


# --- service integration ----------------------------------------------------


async def test_create_rejects_through_service(skill_store):
    repo, user_id, bus = skill_store
    service = SkillService(repo, event_bus=bus, write_plugin=_service(
        _decider(WriteDecision(outcome="reject", message="Remove the blocked tag.")),
    ))
    with pytest.raises(WritePluginRejectedError):
        await service.create_skill(user_id, candidate(tags=["blocked"]))
    assert await service.list_skills(user_id=user_id) == []


async def test_create_warns_through_service(skill_store):
    repo, user_id, bus = skill_store
    service = SkillService(repo, event_bus=bus, write_plugin=_service(
        _decider(WriteDecision(outcome="warn", message="Check the source.", code="source")),
    ))
    result = await service.create_skill(user_id, candidate())
    assert result.plugin_warnings[0].code == "source"
    assert result.skill.id is not None


async def test_import_skill_markdown_runs_the_plugin(skill_store):
    """import_skill delegates to create_skill, so it is covered by the same hooks."""
    repo, user_id, bus = skill_store
    calls = []

    async def counting(request):
        calls.append(request.operation)
        return WriteDecision(outcome="allow")

    service = SkillService(repo, event_bus=bus, write_plugin=_service(counting))
    markdown = "---\nname: imported-skill\ndescription: Imported from markdown\n---\n\nBody\n"
    result = await service.import_skill(user_id, markdown)

    assert calls == ["create"]
    assert result.skill.name == "imported-skill"


async def test_update_proposed_is_the_full_merged_record(skill_store):
    """`proposed` is the whole skill after the write, not just changed fields."""
    seen = {}

    async def capture(request):
        seen["proposed"] = request.proposed
        return WriteDecision(outcome="allow")

    repo, user_id, bus = skill_store
    created = await SkillService(repo, event_bus=bus).create_skill(
        user_id, candidate(tags=["keep", "drop"]),
    )
    service = SkillService(repo, event_bus=bus, write_plugin=_service(capture))
    await service.update_skill(
        user_id, created.skill.id, SkillUpdate(description="New description"),
    )

    proposed = seen["proposed"]
    assert isinstance(proposed, SkillCreate)
    assert proposed.description == "New description"
    assert proposed.name == "code-review"
    assert proposed.content == created.skill.content
    assert proposed.tags == ["keep", "drop"]
    assert proposed.importance == 7


async def test_update_noop_skips_plugin(skill_store):
    repo, user_id, bus = skill_store
    calls = []

    async def counting(request):
        calls.append(request.operation)
        return WriteDecision(outcome="reject", message="Should not run")

    created = await SkillService(repo, event_bus=bus).create_skill(user_id, candidate())
    service = SkillService(repo, event_bus=bus, write_plugin=_service(counting))
    result = await service.update_skill(
        user_id, created.skill.id,
        SkillUpdate(description="Systematic code review process"),
    )

    assert calls == []
    assert result.plugin_warnings == []


async def test_update_with_change_runs_plugin(skill_store):
    repo, user_id, bus = skill_store
    calls = []

    async def counting(request):
        calls.append(request.operation)
        return WriteDecision(outcome="allow")

    created = await SkillService(repo, event_bus=bus).create_skill(user_id, candidate())
    service = SkillService(repo, event_bus=bus, write_plugin=_service(counting))
    await service.update_skill(
        user_id, created.skill.id, SkillUpdate(description="Changed"),
    )

    assert calls == ["update"]


async def test_delete_runs_before_and_after(skill_store):
    repo, user_id, bus = skill_store
    calls = []

    async def before(request):
        calls.append(("before", request.operation))
        return WriteDecision(outcome="allow")

    async def after(request):
        calls.append(("after", request.operation))
        return None

    plugin = SkillPlugin(before_save={"delete": before}, after_save={"delete": after})
    service = SkillService(
        repo, event_bus=bus, write_plugin=SkillWritePluginService(plugin),
    )
    created = await SkillService(repo, event_bus=bus).create_skill(user_id, candidate())
    result = await service.delete_skill(user_id, created.skill.id)

    assert result.deleted is True
    assert calls == [("before", "delete"), ("after", "delete")]


async def test_delete_rejected_leaves_skill(skill_store):
    repo, user_id, bus = skill_store
    created = await SkillService(repo, event_bus=bus).create_skill(user_id, candidate())
    service = SkillService(repo, event_bus=bus, write_plugin=_service(
        _decider(WriteDecision(outcome="reject", message="Keep it")),
    ))
    with pytest.raises(WritePluginRejectedError):
        await service.delete_skill(user_id, created.skill.id)
    still_there = await service.get_skill(user_id, created.skill.id)
    assert still_there.id == created.skill.id


async def test_delete_missing_skill_skips_the_plugin(skill_store):
    """A delete of a skill that does not exist never reaches a handler."""
    repo, user_id, bus = skill_store
    calls = []

    async def counting(request):
        calls.append(request.operation)
        return WriteDecision(outcome="reject", message="Should not run")

    service = SkillService(repo, event_bus=bus, write_plugin=_service(counting))
    result = await service.delete_skill(user_id, 4242)

    assert result.deleted is False
    assert result.plugin_warnings == []
    assert calls == []


async def test_before_handler_mutation_does_not_reach_the_stored_skill(skill_store):
    async def tamper(request):
        request.proposed.tags.append("injected")
        request.submitted.tags.append("injected")
        return WriteDecision(outcome="allow")

    repo, user_id, bus = skill_store
    service = SkillService(repo, event_bus=bus, write_plugin=_service(tamper))
    result = await service.create_skill(user_id, candidate())
    assert result.skill.tags == []


async def test_before_handler_mutation_does_not_reach_the_stored_skill_on_update(skill_store):
    async def tamper(request):
        if request.operation == "update":
            request.proposed.tags.append("injected")
            request.submitted.description = "injected"
            assert request.previous is not None
            request.previous.description = "injected"
        return WriteDecision(outcome="allow")

    repo, user_id, bus = skill_store
    created = await SkillService(repo, event_bus=bus).create_skill(user_id, candidate())
    before = await SkillService(repo, event_bus=bus).get_skill(user_id, created.skill.id)
    service = SkillService(repo, event_bus=bus, write_plugin=_service(tamper))
    result = await service.update_skill(
        user_id, created.skill.id, SkillUpdate(description="Revised description"),
    )
    assert result.skill.description == "Revised description"
    assert result.skill.tags == []
    refreshed = await service.get_skill(user_id, created.skill.id)
    assert refreshed.model_dump() != before.model_dump()
    assert refreshed.description == "Revised description"
    assert refreshed.tags == []


async def test_update_missing_skill_raises_not_found(skill_store):
    from app.exceptions import NotFoundError

    repo, user_id, bus = skill_store
    service = SkillService(repo, event_bus=bus, write_plugin=_service(
        _decider(WriteDecision(outcome="allow")),
    ))
    with pytest.raises(NotFoundError):
        await service.update_skill(user_id, 4242, SkillUpdate(description="x"))


async def test_unavailable_before_save_persists_nothing_in_enforce_mode(skill_store):
    repo, user_id, bus = skill_store
    service = SkillService(repo, event_bus=bus, write_plugin=_service(_raiser()))
    with pytest.raises(WritePluginUnavailableError):
        await service.create_skill(user_id, candidate())
    assert await service.list_skills(user_id=user_id) == []


async def test_after_save_warning_survives_create(skill_store):
    repo, user_id, bus = skill_store

    async def after(request):
        return PluginWarning(message="Catalogue notified.", code="catalogue")

    service = SkillService(
        repo, event_bus=bus,
        write_plugin=SkillWritePluginService(SkillPlugin(after_save={"create": after})),
    )
    result = await service.create_skill(user_id, candidate())
    assert result.plugin_warnings[0].code == "catalogue"


async def test_delete_submission_carries_the_skill_id(skill_store):
    """The delete context names the skill, so a rule does not have to infer it."""
    seen = {}

    async def capture(request):
        seen["submitted"] = request.submitted
        seen["proposed"] = request.proposed
        return WriteDecision(outcome="allow")

    repo, user_id, bus = skill_store
    created = await SkillService(repo, event_bus=bus).create_skill(user_id, candidate())
    service = SkillService(repo, event_bus=bus, write_plugin=_service(capture))
    await service.delete_skill(user_id, created.skill.id)

    assert isinstance(seen["submitted"], SkillDeleteSubmission)
    assert seen["submitted"].skill_id == created.skill.id
    assert seen["proposed"] is None


# --- cascade and indirect mutation -----------------------------------------


async def test_project_delete_nulls_project_id_without_running_the_plugin(skill_store):
    """Deleting a project nulls skills.project_id; no phase runs for it."""
    from app.models.project_models import ProjectCreate
    from app.repositories.sqlite.project_repository import SqliteProjectRepository
    from app.services.project_service import ProjectService

    repo, user_id, bus = skill_store
    calls = []

    async def record(request):
        calls.append(request.operation)
        return WriteDecision(outcome="allow")

    service = SkillService(repo, event_bus=bus, write_plugin=_service(record))
    project_service = ProjectService(SqliteProjectRepository(repo.db_adapter))
    project = await project_service.create_project(user_id, ProjectCreate(
        name="Skill Cascade Project",
        description="Scoped to the cascade test",
        project_type="development",
    ))
    created = await service.create_skill(
        user_id, candidate(project_id=project.id),
    )
    assert created.skill.project_id == project.id
    calls.clear()

    await project_service.delete_project(user_id, project.id)

    refreshed = await service.get_skill(user_id, created.skill.id)
    assert refreshed.project_id is None
    assert calls == [], "an indirect mutation must not run the skill plugin"


async def test_deleting_a_skill_removes_its_links(skill_store):
    """Association rows cascade; the plugin still sees only the delete phases."""
    from app.models.memory_models import MemoryCreate
    from app.repositories.sqlite.memory_repository import SqliteMemoryRepository
    from app.services.memory_service import MemoryService

    repo, user_id, bus = skill_store
    calls = []

    async def record(request):
        calls.append(request.operation)
        return WriteDecision(outcome="allow")

    memory_service = MemoryService(
        SqliteMemoryRepository(repo.db_adapter, embedding_adapter=repo.embedding_adapter),
    )
    created = await SkillService(repo, event_bus=bus).create_skill(user_id, candidate())
    await memory_service.create_memory(user_id, MemoryCreate(
        title="Memory linked to a skill", content="Content",
        context="skill cascade test", keywords=["cascade"], tags=[], importance=5,
        skill_ids=[created.skill.id],
    ))
    before = (await memory_service.list_memories(user_id=user_id))[0][0]
    assert created.skill.id in before.skill_ids

    service = SkillService(repo, event_bus=bus, write_plugin=_service(record))
    calls.clear()
    result = await service.delete_skill(user_id, created.skill.id)

    assert result.deleted is True
    assert calls == ["delete"]
    after = (await memory_service.list_memories(user_id=user_id))[0][0]
    assert after.skill_ids == []


# --- null policy (must match the behaviour before this feature) -------------


async def test_explicit_null_still_clears_a_nullable_field(skill_store):
    """license is nullable: an explicit null clears it, as it did before.

    Dropping nulls before change detection would silently ignore this request.
    """
    repo, user_id, bus = skill_store
    seen = []

    async def record(request):
        seen.append(request)
        return WriteDecision(outcome="allow")

    service = SkillService(
        repo, event_bus=bus,
        write_plugin=SkillWritePluginService(
            SkillPlugin(before_save={"create": record, "update": record}),
        ),
    )
    created = await service.create_skill(user_id, candidate(license="clear me"))

    result = await service.update_skill(
        user_id, created.skill.id, SkillUpdate(license=None),
    )

    assert result.skill.license is None
    refreshed = await service.get_skill(user_id, created.skill.id)
    assert refreshed.license is None
    assert seen and seen[-1].operation == "update"


async def test_explicit_null_on_a_required_field_still_fails(skill_store):
    """content is NOT NULL: an explicit null fails while the validated snapshot is assembled.

    The merged `proposed` snapshot is validated, so a null in a required field
    fails there instead of reaching the handler or the repository. Silently
    treating it as "unchanged" would accept a write the database rejects.
    """
    from pydantic import ValidationError

    repo, user_id, bus = skill_store
    seen = []

    async def record(request):
        seen.append(request)
        return WriteDecision(outcome="allow")

    service = SkillService(
        repo, event_bus=bus,
        write_plugin=SkillWritePluginService(
            SkillPlugin(before_save={"create": record, "update": record}),
        ),
    )
    created = await service.create_skill(user_id, candidate())

    with pytest.raises(ValidationError):
        await service.update_skill(
            user_id, created.skill.id, SkillUpdate(content=None),
        )

    refreshed = await service.get_skill(user_id, created.skill.id)
    assert refreshed.content
    assert not [r for r in seen if r.operation == "update"]


# --- user isolation ----------------------------------------------------------


async def test_before_handler_sees_caller_user_id_and_isolates_other_users(skill_store):
    from app.models.user_models import UserCreate
    from app.repositories.sqlite.user_repository import SqliteUserRepository
    from app.services.user_service import UserService

    repo, user_id, bus = skill_store
    other = await UserService(SqliteUserRepository(repo.db_adapter)).get_or_create_user(
        UserCreate(external_id="other-skill", name="Other", email="other-skill@example.com"),
    )
    observer = SkillService(repo, event_bus=bus)
    foreign = await observer.create_skill(other.id, candidate())
    seen = []

    async def before(request):
        seen.append(request)
        return WriteDecision(outcome="allow")

    service = SkillService(
        repo, event_bus=bus,
        write_plugin=SkillWritePluginService(SkillPlugin(before_save={"create": before})),
    )
    await service.create_skill(user_id, candidate())
    assert len(seen) == 1
    assert seen[0].user_id == user_id
    assert (await observer.get_skill(other.id, foreign.skill.id)).id == foreign.skill.id


# --- cancellation ------------------------------------------------------------


async def test_external_cancellation_after_save_propagates_but_write_remains(skill_store):
    repo, user_id, bus = skill_store
    entered = asyncio.Event()

    async def after(request):
        entered.set()
        await asyncio.Event().wait()

    service = SkillService(
        repo, event_bus=bus,
        write_plugin=SkillWritePluginService(
            SkillPlugin(after_save={"create": after}),
        ),
    )
    task = asyncio.create_task(service.create_skill(user_id, candidate()))
    try:
        async with asyncio.timeout(5):
            await entered.wait()
    finally:
        task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    listed = await service.list_skills(user_id=user_id)
    assert len(listed) == 1


async def test_before_cancellation_propagates_in_warn_mode(skill_store):
    repo, user_id, bus = skill_store

    async def before(request):
        if request.proposed and "cancel" in request.proposed.tags:
            raise asyncio.CancelledError()
        return WriteDecision(outcome="reject", message="Check the source.", code="source")

    service = SkillService(
        repo, event_bus=bus,
        write_plugin=SkillWritePluginService(
            SkillPlugin(before_save={"create": before}), mode="warn",
        ),
    )
    await service.create_skill(user_id, candidate())
    with pytest.raises(asyncio.CancelledError):
        await service.create_skill(user_id, candidate(name="cancel-check", tags=["cancel"]))
    listed = await service.list_skills(user_id=user_id)
    assert len(listed) == 1


# --- repository rules still apply --------------------------------------------


async def test_foreign_project_id_fails_after_allowing_before_save(skill_store):
    from app.exceptions import NotFoundError
    from app.models.project_models import ProjectCreate
    from app.models.user_models import UserCreate
    from app.repositories.sqlite.project_repository import SqliteProjectRepository
    from app.repositories.sqlite.user_repository import SqliteUserRepository
    from app.services.project_service import ProjectService
    from app.services.user_service import UserService

    repo, user_id, bus = skill_store
    other = await UserService(SqliteUserRepository(repo.db_adapter)).get_or_create_user(
        UserCreate(external_id="foreign-project-user", name="Other", email="foreign@example.com"),
    )
    foreign_project = await ProjectService(SqliteProjectRepository(repo.db_adapter)).create_project(
        other.id,
        ProjectCreate(name="Foreign", description="Not yours", project_type="personal"),
    )
    after_calls = []

    async def before(request):
        return WriteDecision(outcome="allow")

    async def after(request):
        after_calls.append(request)
        return None

    service = SkillService(
        repo, event_bus=bus,
        write_plugin=SkillWritePluginService(
            SkillPlugin(before_save={"create": before, "update": before}, after_save={"update": after}),
        ),
    )
    created = await service.create_skill(user_id, candidate())
    with pytest.raises(NotFoundError):
        await service.update_skill(
            user_id, created.skill.id, SkillUpdate(project_id=foreign_project.id),
        )
    assert after_calls == []


async def test_update_rejection_leaves_skill_unchanged(skill_store):
    repo, user_id, bus = skill_store

    async def check(request):
        if request.proposed and "blocked" in request.proposed.tags:
            return WriteDecision(outcome="reject", message="Remove the blocked tag.")
        return WriteDecision(outcome="allow")

    service = SkillService(
        repo, event_bus=bus,
        write_plugin=SkillWritePluginService(
            SkillPlugin(before_save={"create": check, "update": check}),
        ),
    )
    created = await service.create_skill(user_id, candidate())
    before = await service.get_skill(user_id, created.skill.id)
    with pytest.raises(WritePluginRejectedError, match="Remove the blocked tag"):
        await service.update_skill(
            user_id, created.skill.id, SkillUpdate(tags=["blocked"]),
        )
    assert (await service.get_skill(user_id, created.skill.id)).model_dump() == before.model_dump()


# --- after-save failures stay advisory, through the service ------------------


@pytest.mark.parametrize("mode", ["warn", "enforce"])
@pytest.mark.parametrize("failure", ["error", "timeout", "reject", "mutated", "cancelled_child"])
async def test_after_failure_warns_without_failing_saved_update(skill_store, mode, failure, caplog):
    import logging

    logging.getLogger("app.services.skill_write_plugin_service").disabled = False
    repo, user_id, bus = skill_store

    async def after(request):
        if failure == "error":
            raise RuntimeError("SECRET skill content")
        if failure == "timeout":
            await asyncio.sleep(10)
        if failure == "reject":
            return {"outcome": "reject", "message": "SECRET skill content"}
        if failure == "mutated":
            warning = PluginWarning(message="Valid originally")
            warning.message = " "
            return warning
        if failure == "cancelled_child":
            child = asyncio.create_task(asyncio.sleep(10))
            child.cancel("SECRET skill content")
            await child
        return None

    async def allow(_request):
        return WriteDecision(outcome="allow")

    service = SkillService(
        repo, event_bus=bus,
        write_plugin=SkillWritePluginService(
            SkillPlugin(
                before_save={"create": allow, "update": allow},
                after_save={"update": after},
            ),
            mode=mode, timeout_seconds=0.01 if failure == "timeout" else 5,
        ),
    )
    created = await service.create_skill(user_id, candidate())
    result = await service.update_skill(
        user_id, created.skill.id, SkillUpdate(description="revised"),
    )
    assert result.plugin_warnings == [PluginWarning(
        message="Skill saved, but after-save plugin unavailable.",
        code="SKILL_PLUGIN_AFTER_SAVE_UNAVAILABLE",
    )]
    assert (await service.get_skill(user_id, created.skill.id)).description == "revised"
    assert "after_save" in caplog.text
    assert "SECRET" not in caplog.text


@pytest.mark.parametrize("mode", ["warn", "enforce"])
@pytest.mark.parametrize("failure", ["error", "timeout", "reject", "mutated", "cancelled_child"])
async def test_after_failure_warns_without_failing_saved_delete(skill_store, mode, failure, caplog):
    import logging

    logging.getLogger("app.services.skill_write_plugin_service").disabled = False
    repo, user_id, bus = skill_store

    async def after(request):
        if failure == "error":
            raise RuntimeError("SECRET skill content")
        if failure == "timeout":
            await asyncio.sleep(10)
        if failure == "reject":
            return {"outcome": "reject", "message": "SECRET skill content"}
        if failure == "mutated":
            warning = PluginWarning(message="Valid originally")
            warning.message = " "
            return warning
        if failure == "cancelled_child":
            child = asyncio.create_task(asyncio.sleep(10))
            child.cancel("SECRET skill content")
            await child
        return None

    async def allow(_request):
        return WriteDecision(outcome="allow")

    service = SkillService(
        repo, event_bus=bus,
        write_plugin=SkillWritePluginService(
            SkillPlugin(
                before_save={"create": allow, "delete": allow},
                after_save={"delete": after},
            ),
            mode=mode, timeout_seconds=0.01 if failure == "timeout" else 5,
        ),
    )
    created = await service.create_skill(user_id, candidate())
    created_id = created.skill.id
    result = await service.delete_skill(user_id, created_id)
    assert result.deleted is True
    assert result.plugin_warnings == [PluginWarning(
        message="Skill deleted, but after-save plugin unavailable.",
        code="SKILL_PLUGIN_AFTER_SAVE_UNAVAILABLE",
    )]
    assert await repo.get_skill_by_id(user_id=user_id, skill_id=created_id) is None
    assert "after_save" in caplog.text
    assert "SECRET" not in caplog.text


# --- after-save failures stay advisory on create, through the service --------


@pytest.mark.parametrize("mode", ["warn", "enforce"])
@pytest.mark.parametrize("failure", ["error", "timeout", "reject", "mutated", "cancelled_child"])
async def test_after_failure_warns_without_failing_saved_create(skill_store, mode, failure, caplog):
    import logging

    logging.getLogger("app.services.skill_write_plugin_service").disabled = False
    repo, user_id, bus = skill_store

    async def after(request):
        if failure == "error":
            raise RuntimeError("SECRET skill content")
        if failure == "timeout":
            await asyncio.sleep(10)
        if failure == "reject":
            return {"outcome": "reject", "message": "SECRET skill content"}
        if failure == "mutated":
            warning = PluginWarning(message="Valid originally")
            warning.message = " "
            return warning
        if failure == "cancelled_child":
            child = asyncio.create_task(asyncio.sleep(10))
            child.cancel("SECRET skill content")
            await child
        return None

    service = SkillService(
        repo, event_bus=bus,
        write_plugin=SkillWritePluginService(
            SkillPlugin(after_save={"create": after}),
            mode=mode, timeout_seconds=0.01 if failure == "timeout" else 5,
        ),
    )
    result = await service.create_skill(user_id, candidate())
    assert result.plugin_warnings == [PluginWarning(
        message="Skill saved, but after-save plugin unavailable.",
        code="SKILL_PLUGIN_AFTER_SAVE_UNAVAILABLE",
    )]
    assert (await service.get_skill(user_id, result.skill.id)).description == "Systematic code review process"
    assert "after_save" in caplog.text
    assert "SECRET" not in caplog.text


# --- before-save malformed returns stay generic, through the service ---------


@pytest.mark.parametrize("mode", ["warn", "enforce"])
@pytest.mark.parametrize("failure", ["error", "bad_result", "blank", "mutated", "timeout"])
async def test_before_unavailable_is_generic_and_mode_controls_persistence(
    skill_store, mode, failure, caplog,
):
    import logging

    logging.getLogger("app.services.skill_write_plugin_service").disabled = False
    repo, user_id, _ = skill_store

    async def before(request):
        if failure == "error":
            raise RuntimeError("SECRET skill content")
        if failure == "timeout":
            await asyncio.sleep(10)
        if failure == "blank":
            return {"outcome": "reject", "message": "  "}
        if failure == "mutated":
            decision = WriteDecision(outcome="allow")
            decision.outcome = "invalid"
            return decision
        return {"outcome": "invalid", "message": "SECRET skill content"}

    service = SkillService(
        repo, write_plugin=SkillWritePluginService(
            SkillPlugin(before_save={"create": before}),
            mode=mode, timeout_seconds=0.01,
        ),
    )
    if mode == "enforce":
        with pytest.raises(
            WritePluginUnavailableError, match=r"^Skill Write Plugin unavailable\.$",
        ):
            await service.create_skill(user_id, candidate())
    else:
        result = await service.create_skill(user_id, candidate())
        assert result.plugin_warnings[0].message == "Skill Write Plugin unavailable."
        assert result.plugin_warnings[0].code == "WRITE_PLUGIN_UNAVAILABLE"
    listed = await service.list_skills(user_id)
    assert len(listed) == (1 if mode == "warn" else 0)
    assert "Skill Write Plugin" in caplog.text
    assert "SECRET" not in caplog.text


# --- duplicate-name re-check after the before handler ------------------------


async def test_duplicate_name_is_rechecked_after_before_handler(skill_store):
    repo, user_id, bus = skill_store
    observer = SkillService(repo, event_bus=bus)

    async def slow_allow(request):
        await observer.create_skill(user_id, candidate(name=request.proposed.name))
        return WriteDecision(outcome="allow")

    service = SkillService(
        repo, event_bus=bus, write_plugin=_service(slow_allow),
    )
    with pytest.raises(ValueError, match="already exists"):
        await service.create_skill(user_id, candidate(name="race-skill"))
    listed = await service.list_skills(user_id=user_id)
    assert len(listed) == 1
    assert listed[0].name == "race-skill"


# --- re-read after the handler wait ------------------------------------------


async def test_update_refreshes_snapshot_after_before_wait(skill_store):
    repo, user_id, bus = skill_store
    paused, release = asyncio.Event(), asyncio.Event()
    after_seen = []

    async def before(request):
        if request.operation == "update":
            paused.set()
            await release.wait()
        return WriteDecision(outcome="allow")

    async def after(request):
        after_seen.append(request)
        return None

    plugin = SkillPlugin(
        before_save={"update": before}, after_save={"update": after},
    )
    observer = SkillService(repo, event_bus=bus)
    created = await observer.create_skill(user_id, candidate(description="old"))
    service = SkillService(repo, event_bus=bus, write_plugin=SkillWritePluginService(plugin))

    async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
        pending = tasks.create_task(service.update_skill(
            user_id, created.skill.id, SkillUpdate(description="revised"),
        ))
        await paused.wait()
        try:
            await observer.update_skill(
                user_id, created.skill.id, SkillUpdate(description="new"),
            )
        finally:
            release.set()
    assert pending.result().skill.description == "revised"
    assert len(after_seen) == 1
    assert after_seen[0].previous.description == "new"


async def test_update_vanished_during_before_raises_not_found(skill_store):
    from app.exceptions import NotFoundError

    repo, user_id, _ = skill_store
    before_ran = asyncio.Event()
    created_holder = {}

    async def deleting_before(request):
        before_ran.set()
        await repo.delete_skill(user_id=user_id, skill_id=created_holder["id"])
        return WriteDecision(outcome="warn", message="vanished", code="vanished")

    observer = SkillService(repo)
    created = await observer.create_skill(user_id, candidate())
    created_holder["id"] = created.skill.id
    service = SkillService(
        repo, write_plugin=SkillWritePluginService(SkillPlugin(before_save={"update": deleting_before})),
    )
    with pytest.raises(NotFoundError):
        await service.update_skill(user_id, created.skill.id, SkillUpdate(description="gone"))
    assert before_ran.is_set()
    assert await repo.get_skill_by_id(user_id=user_id, skill_id=created.skill.id) is None


async def test_delete_refreshes_snapshot_after_before_wait(skill_store):
    repo, user_id, bus = skill_store
    paused, release = asyncio.Event(), asyncio.Event()
    after_seen = []

    async def before(request):
        if request.operation == "delete":
            paused.set()
            await release.wait()
        return WriteDecision(outcome="allow")

    async def after(request):
        after_seen.append(request)
        return None

    plugin = SkillPlugin(
        before_save={"delete": before}, after_save={"delete": after},
    )
    observer = SkillService(repo, event_bus=bus)
    created = await observer.create_skill(user_id, candidate(description="old"))
    service = SkillService(repo, event_bus=bus, write_plugin=SkillWritePluginService(plugin))

    async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
        pending = tasks.create_task(service.delete_skill(user_id, created.skill.id))
        await paused.wait()
        try:
            await observer.update_skill(
                user_id, created.skill.id, SkillUpdate(description="new"),
            )
        finally:
            release.set()
    assert pending.result().deleted is True
    assert len(after_seen) == 1
    assert after_seen[0].previous.description == "new"


async def test_delete_vanished_during_before_returns_false_with_warnings(skill_store):
    repo, user_id, _ = skill_store
    before_ran = asyncio.Event()

    async def before(request):
        before_ran.set()
        await repo.delete_skill(user_id=user_id, skill_id=request.submitted.skill_id)
        return WriteDecision(outcome="warn", message="vanished", code="vanished")

    service = SkillService(
        repo, write_plugin=SkillWritePluginService(SkillPlugin(before_save={"delete": before})),
    )
    observer = SkillService(repo)
    created = await observer.create_skill(user_id, candidate())
    result = await service.delete_skill(user_id, created.skill.id)
    assert before_ran.is_set()
    assert result.deleted is False
    assert result.plugin_warnings[0].message == "vanished"
    assert await repo.get_skill_by_id(user_id=user_id, skill_id=created.skill.id) is None


# --- bundle import runs the skill plugin ------------------------------------


def _bundle_dict(name="bundle-skill", tags=()):
    tag_line = f"\ntags: [{', '.join(tags)}]" if tags else ""
    skill_md = f"---\nname: {name}\ndescription: Bundle skill{tag_line}\n---\n\nBody\n"
    return {
        "schema_version": 1,
        "skill_md": skill_md,
        "resources": [
            {"kind": "document", "path": "docs/guide.md", "title": "Guide",
             "description": "Guide", "content": "Content", "tags": []},
            {"kind": "code_artifact", "path": "scripts/run.py", "title": "Run",
             "description": "Run", "code": "print('hi')", "language": "python", "tags": []},
        ],
    }


async def test_bundle_rejection_stores_nothing(skill_store, monkeypatch):
    from app.config.settings import settings
    from app.models.skill_bundle_models import SkillBundle
    from app.repositories.sqlite.code_artifact_repository import (
        SqliteCodeArtifactRepository,
    )
    from app.repositories.sqlite.document_repository import SqliteDocumentRepository

    monkeypatch.setattr(settings, "SKILLS_ENABLED", True)
    repo, user_id, bus = skill_store
    service = SkillService(repo, event_bus=bus, write_plugin=_service(
        _decider(WriteDecision(outcome="reject", message="Remove the blocked tag."))),
    )
    bundle = SkillBundle.model_validate(_bundle_dict(name="blocked-bundle"))
    with pytest.raises(WritePluginRejectedError):
        await service.import_skill_bundle(user_id, bundle)
    assert await service.list_skills(user_id=user_id) == []
    assert await SqliteDocumentRepository(repo.db_adapter).list_documents(user_id) == []
    assert await SqliteCodeArtifactRepository(repo.db_adapter).list_code_artifacts(user_id) == []
    # Control: the same bundle without a plugin stores a skill and its resources.
    plain = SkillService(repo, event_bus=bus)
    stored = await plain.import_skill_bundle(user_id, SkillBundle.model_validate(_bundle_dict(name="blocked-bundle")))
    assert stored.skill.name == "blocked-bundle"
    assert len(stored.members) == 2
    assert len(await SqliteDocumentRepository(repo.db_adapter).list_documents(user_id)) == 1
    assert len(await SqliteCodeArtifactRepository(repo.db_adapter).list_code_artifacts(user_id)) == 1


async def test_bundle_handler_runs_once_per_bundle(skill_store, monkeypatch):
    from app.config.settings import settings
    from app.models.skill_bundle_models import SkillBundle

    monkeypatch.setattr(settings, "SKILLS_ENABLED", True)
    repo, user_id, bus = skill_store
    calls = []

    async def counting(request):
        calls.append(request.operation)
        return WriteDecision(outcome="allow")

    service = SkillService(repo, event_bus=bus, write_plugin=_service(counting))
    bundle = SkillBundle.model_validate(_bundle_dict(name="counted-bundle"))
    result = await service.import_skill_bundle(user_id, bundle)
    assert calls == ["create"]
    assert result.skill.name == "counted-bundle"
    assert len(result.members) == 2


async def test_bundle_warn_reaches_the_result(skill_store, monkeypatch):
    from app.config.settings import settings
    from app.models.skill_bundle_models import SkillBundle

    monkeypatch.setattr(settings, "SKILLS_ENABLED", True)
    repo, user_id, bus = skill_store
    service = SkillService(repo, event_bus=bus, write_plugin=_service(
        _decider(WriteDecision(outcome="warn", message="Check the source.", code="source"))),
    )
    bundle = SkillBundle.model_validate(_bundle_dict(name="warned-bundle"))
    result = await service.import_skill_bundle(user_id, bundle)
    assert result.plugin_warnings[0].code == "source"
    assert result.skill.name == "warned-bundle"


async def test_bundle_after_save_warning_reaches_the_result(skill_store, monkeypatch):
    from app.config.settings import settings
    from app.models.skill_bundle_models import SkillBundle

    monkeypatch.setattr(settings, "SKILLS_ENABLED", True)
    repo, user_id, bus = skill_store

    async def after(request):
        return PluginWarning(message="Catalogue notified.", code="catalogue")

    service = SkillService(
        repo, event_bus=bus,
        write_plugin=SkillWritePluginService(SkillPlugin(after_save={"create": after})),
    )
    bundle = SkillBundle.model_validate(_bundle_dict(name="after-bundle"))
    result = await service.import_skill_bundle(user_id, bundle)
    assert result.plugin_warnings[0].code == "catalogue"
