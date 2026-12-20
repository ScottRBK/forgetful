"""Shared SQLAlchemy Core repository. Both backends serialize writes to each session."""

import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.exceptions import ConflictError, NotFoundError
from app.models.session_models import PAGE_BYTES, validate_record_batch, wire_json


def _now():
    return datetime.now(UTC).isoformat(timespec="microseconds")


def _prompt_text(record):
    payload = record.payload
    update = payload.get("update", {})
    if record.kind == "update" and update.get("sessionUpdate") == "user_message_chunk":
        block = update["content"]
        return block["text"][:240] if block.get("type") == "text" else ""
    if record.kind != "prompt":
        return ""
    return "".join(
        block["text"]
        for block in payload.get("prompt", [])
        if block.get("type") == "text" and isinstance(block.get("text"), str)
    )[:240]


def _card_info(info):
    title = info.get("title")
    updated = info.get("updatedAt")
    return {
        "cwd": wire_json(info["cwd"]),
        "title": wire_json(title[:500]) if isinstance(title, str) else None,
        "source_updated_at": wire_json(updated[:80]) if isinstance(updated, str) else None,
    }


class SqlSessionRepository:
    def __init__(self, adapter, tables, *, sqlite: bool):
        self.adapter = adapter
        self.sessions = tables.agent_sessions
        self.records = tables.agent_session_records
        self.links = tables.agent_session_projects
        self.projects = tables.ProjectsTable.__table__
        self.sqlite = sqlite

    def _owner(self, owner):
        return str(owner) if self.sqlite else owner

    @asynccontextmanager
    async def _write(self, owner):
        async with self.adapter.session(owner) as db:
            if self.sqlite:
                await db.execute(text("BEGIN IMMEDIATE"))
            yield db

    async def _session(self, db, owner, session_id, *columns, lock=False):
        s = self.sessions.c
        stmt = select(*(columns or [self.sessions])).where(
            s.user_id == self._owner(owner), s.id == session_id,
        )
        if lock:
            stmt = stmt.with_for_update()
        row = (await db.execute(stmt)).mappings().one_or_none()
        if row is None:
            raise NotFoundError("Session not found")
        return row

    async def _replace_projects(self, db, owner, session_id, project_ids):
        ids = sorted(set(project_ids))
        if ids:
            p = self.projects.c
            found = await db.scalars(
                select(p.id)
                .where(
                    p.user_id == self._owner(owner),
                    p.id.in_(ids),
                )
                .order_by(p.id)
                .with_for_update(read=True),
            )
            if list(found) != ids:
                raise NotFoundError("Project not found")
        await db.execute(delete(self.links).where(self.links.c.session_id == session_id))
        if ids:
            await db.execute(insert(self.links), [{"session_id": session_id, "project_id": p} for p in ids])

    async def create(self, owner, data):
        s = self.sessions.c
        native_id = wire_json(data.info["sessionId"])
        namespace = wire_json(data.source.namespace)
        user_id = self._owner(owner)
        stamp = _now()
        dialect_insert = sqlite_insert if self.sqlite else pg_insert
        stmt = (
            dialect_insert(self.sessions)
            .values(
                user_id=user_id,
                namespace=namespace,
                native_id=native_id,
                **_card_info(data.info),
                agent=wire_json(data.source.agent_name),
                info=wire_json(data.info),
                source=wire_json(data.source.model_dump()),
                protocol_version=data.protocol_version,
                created_at=stamp,
                updated_at=stamp,
            )
            .on_conflict_do_nothing(index_elements=[s.user_id, s.namespace, s.native_id])
            .returning(s.id)
        )
        async with self._write(owner) as db:
            session_id = await db.scalar(stmt)
            if session_id is not None:
                await self._replace_projects(db, owner, session_id, data.project_ids)
                return {"id": session_id, "created": True}
            session_id = await db.scalar(
                select(s.id)
                .where(
                    s.user_id == user_id,
                    s.namespace == namespace,
                    s.native_id == native_id,
                )
                .with_for_update(),
            )
            if session_id is None:
                raise ConflictError("Session was concurrently deleted; retry create")
            return {"id": session_id, "created": False}

    async def _memberships(self, db, ids):
        links = self.links.c
        memberships = {i: [] for i in ids}
        for sid, pid in await db.execute(
            select(links.session_id, links.project_id)
            .where(
                links.session_id.in_(ids),
            )
            .order_by(links.project_id),
        ):
            memberships[sid].append(pid)
        return memberships

    async def _detail(self, db, row):
        memberships = await self._memberships(db, [row.id])
        return {
            "id": row.id,
            "protocol_version": row.protocol_version,
            "source": json.loads(row.source),
            "info": json.loads(row.info),
            "project_ids": memberships[row.id],
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }

    async def get(self, owner, session_id):
        async with self.adapter.snapshot_session(owner) as db:
            return await self._detail(db, await self._session(db, owner, session_id))

    async def list_sessions(self, owner, query):
        s = self.sessions.c
        conditions = [s.user_id == self._owner(owner)]
        if query.cwd is not None:
            conditions.append(s.cwd == wire_json(query.cwd))
        if query.agent is not None:
            conditions.append(s.agent == wire_json(query.agent))
        if query.project_id is not None:
            conditions.append(
                s.id.in_(select(self.links.c.session_id).where(self.links.c.project_id == query.project_id)),
            )
        async with self.adapter.snapshot_session(owner) as db:
            total = await db.scalar(select(func.count()).select_from(self.sessions).where(*conditions))
            rows = (
                (
                    await db.execute(
                        select(
                            s.id,
                            s.title,
                            s.cwd,
                            s.source_updated_at,
                            s.agent,
                            s.prompt_preview,
                            s.created_at,
                            s.updated_at,
                        )
                        .where(*conditions)
                        .order_by(
                            s.updated_at.desc(),
                            s.id.desc(),
                        )
                        .limit(query.limit)
                        .offset(query.offset),
                    )
                )
                .mappings()
                .all()
            )
            memberships = await self._memberships(db, [row.id for row in rows])
            cards = []
            for row in rows:
                cards.append(
                    {
                        "id": row.id,
                        "title": json.loads(row.title) if row.title else None,
                        "cwd": json.loads(row.cwd),
                        "source_updated_at": json.loads(row.source_updated_at)
                        if row.source_updated_at
                        else None,
                        "agent": json.loads(row.agent),
                        "project_ids": memberships[row.id],
                        "prompt_preview": json.loads(row.prompt_preview) if row.prompt_preview else None,
                        "created_at": row.created_at,
                        "updated_at": row.updated_at,
                    },
                )
            return {"sessions": cards, "total": total, "limit": query.limit, "offset": query.offset}

    async def update(self, owner, session_id, data):
        async with self._write(owner) as db:
            row = await self._session(db, owner, session_id, lock=True)
            changes = {"updated_at": _now()}
            if data.info is not None:
                if wire_json(data.info["sessionId"]) != row.native_id:
                    raise ValueError("Cannot change sessionId")
                changes.update(info=wire_json(data.info), **_card_info(data.info))
            if data.project_ids is not None:
                await self._replace_projects(db, owner, session_id, data.project_ids)
            row = (
                (
                    await db.execute(
                        update(self.sessions)
                        .where(self.sessions.c.id == session_id)
                        .values(**changes)
                        .returning(*self.sessions.c),
                    )
                )
                .mappings()
                .one()
            )
            return await self._detail(db, row)

    async def delete(self, owner, session_id):
        async with self._write(owner) as db:
            await self._session(db, owner, session_id, self.sessions.c.id, lock=True)
            await db.execute(delete(self.sessions).where(self.sessions.c.id == session_id))

    async def append(self, owner, session_id, data):
        r = self.records.c
        async with self._write(owner) as db:
            session = await self._session(
                db, owner, session_id, self.sessions.c.native_id, self.sessions.c.prompt_preview, lock=True,
            )
            validate_record_batch(json.loads(session.native_id), data.records)
            inserted = 0
            preview = session.prompt_preview
            for record in data.records:
                body = record.model_dump(mode="json")
                encoded = wire_json(body)
                stream, key = wire_json(record.stream_id), wire_json(record.record_id)
                existing = await db.scalar(
                    select(r.body).where(
                        r.session_id == session_id,
                        r.stream_id == stream,
                        r.record_id == key,
                    ),
                )
                if existing is not None:
                    if existing != encoded:
                        raise ConflictError("Record identity already exists with different data")
                    continue
                payload = body.pop("payload")
                body.update(payload_preview=wire_json(payload)[:512], preview=True)
                await db.execute(
                    insert(self.records).values(
                        session_id=session_id,
                        stream_id=stream,
                        record_id=key,
                        body=encoded,
                        body_size=len(encoded),
                        preview=wire_json(body),
                        recorded_at=_now(),
                    ),
                )
                if preview is None:
                    # Store escaped text so even a JSON NUL round-trips on PostgreSQL.
                    prompt = _prompt_text(record)
                    if prompt:
                        preview = wire_json(prompt)
                inserted += 1
            if inserted:
                await db.execute(
                    update(self.sessions)
                    .where(self.sessions.c.id == session_id)
                    .values(
                        updated_at=_now(),
                        prompt_preview=preview,
                    ),
                )
            return {"inserted": inserted, "already_present": len(data.records) - inserted}

    async def record_page(self, owner, session_id, query, after, *, through=None, row_limit=None):
        r = self.records.c
        limit = row_limit or query.limit
        conditions = [r.session_id == session_id]
        if through is not None:
            conditions.append(r.id >= through if query.newest_first else r.id <= through)
        if query.stream_id is not None:
            conditions.append(r.stream_id == wire_json(query.stream_id))
        if after is not None:
            if through is not None:
                # A pinned turn window includes both original endpoint records.
                conditions.append(r.id <= after if query.newest_first else r.id >= after)
            else:
                conditions.append(r.id < after if query.newest_first else r.id > after)
        order = r.id.desc() if query.newest_first else r.id
        async with self.adapter.snapshot_session(owner) as db:
            await self._session(db, owner, session_id, self.sessions.c.id)
            # Select sizes before bodies so a page of large tool outputs stays bounded.
            size = r.body_size if query.full else func.length(r.preview)
            sizes = await db.execute(select(r.id, size).where(*conditions).order_by(order).limit(limit + 1))
            ids = []
            budget = PAGE_BYTES - 512  # envelope and cursor
            more = False
            for rid, length in sizes:
                if len(ids) == limit or length + 192 > budget:
                    more = True
                    break
                ids.append(rid)
                budget -= length + 192  # receipt metadata and separators
            column = r.body if query.full else r.preview
            records = [
                {**json.loads(body), "id": rid, "session_id": session_id, "recorded_at": stamp}
                for rid, body, stamp in await db.execute(
                    select(r.id, column, r.recorded_at)
                    .where(
                        r.session_id == session_id,
                        r.id.in_(ids),
                    )
                    .order_by(order),
                )
            ]
            return records, more
