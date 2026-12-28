"""Throwaway Forgetful server: a real `forgetful serve` subprocess the agent can reach.

File-backed SQLite (in-memory dies at the process boundary), all feature flags on, no
auth, FastEmbed with the default (warm) model cache. Env is injected at launch because
settings freeze at import time in the child; cwd is the run directory so no repo-local
.env leaks in. Readiness = GET /health -> 200 (503 while initialising).

Harness infrastructure failures raise. Skills and state inspection use the remote CLI
executor. Session seeding uses the trusted HTTP endpoints. The server-side observer
records successful recall reads outside the container mounts.
"""
import json
import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import httpx

from app.routes.cli.remote_executor import RemoteExecutor
from test_harness.session_recall import FIXTURE, PROJECT


class HarnessInfraError(RuntimeError):
    """The harness itself failed - not a finding about the agent or the docs."""


def _plain_client_factory(url: str, token: str | None):
    from fastmcp import Client

    return Client(url)


def _ephemeral_port(host: str) -> int:
    with socket.socket() as sock:
        sock.bind((host, 0))
        return sock.getsockname()[1]


class ThrowawayForgetful:
    def __init__(self, run_dir: Path, boot_timeout: float = 120, *, host: str = "127.0.0.1"):
        self.host = host
        self.run_dir = run_dir
        self.boot_timeout = boot_timeout
        self.port: int | None = None
        self.process: subprocess.Popen | None = None
        self._log_file = None

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    @property
    def mcp_url(self) -> str:
        return f"{self.url}/mcp"

    def _child_env(self) -> dict[str, str]:
        env = dict(os.environ)
        env.update({
            "DATABASE": "SQLite",
            "SQLITE_MEMORY": "false",
            "SQLITE_PATH": str(self.run_dir / "forgetful.db"),
            "SKILLS_ENABLED": "true",
            "SESSIONS_ENABLED": "true",
            "FORGETFUL_SCOPES": "*",
            "FILES_ENABLED": "true",
            "PLANNING_ENABLED": "true",
            "EMBEDDING_PROVIDER": "FastEmbed",
            "EMBEDDING_MODEL": "BAAI/bge-small-en-v1.5",
            "EMBEDDING_DIMENSIONS": "384",
            "RERANKING_ENABLED": "false",
            "FASTMCP_SERVER_AUTH": "",
            "FORGETFUL_SERVER": "",
            "CORS_ENABLED": "false",
            "LOG_LEVEL": "INFO",
        })
        env.pop("FORGETFUL_TOKEN", None)
        env.pop("TEST_HARNESS_OPENCODE_API_KEY", None)
        return env

    def start(self) -> None:
        self.port = _ephemeral_port(self.host)
        self._log_file = (self.run_dir / "server.log").open("w")
        self.process = subprocess.Popen(
            [sys.executable, str(Path(__file__).with_name("serve.py")), "serve", "--transport", "http", "--host", self.host,
             "--port", str(self.port)],
            env=self._child_env(),
            cwd=self.run_dir,
            stdout=self._log_file,
            stderr=subprocess.STDOUT,
        )
        self._wait_until_healthy()

    def _wait_until_healthy(self) -> None:
        deadline = time.monotonic() + self.boot_timeout
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise HarnessInfraError(
                    f"throwaway server exited during boot - see {self.run_dir / 'server.log'}",
                )
            try:
                if httpx.get(f"{self.url}/health", timeout=2).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.25)
        self.stop()
        raise HarnessInfraError(
            f"throwaway server not healthy after {self.boot_timeout}s - "
            f"see {self.run_dir / 'server.log'}",
        )

    def stop(self) -> None:
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=10)
        if self._log_file is not None:
            self._log_file.close()
            self._log_file = None

    async def execute(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        """Trusted harness-side call through the server's own meta-tool path."""
        executor = RemoteExecutor(self.mcp_url, client_factory=_plain_client_factory)
        try:
            return await executor.execute(tool_name, arguments)
        finally:
            await executor.close()

    async def seed_session_recall(self):
        fixture = json.loads(FIXTURE.read_text())
        async with httpx.AsyncClient(base_url=self.url) as client:
            caps = await client.get("/.well-known")
            caps.raise_for_status()
            if not caps.json()["capabilities"].get("sessions"):
                raise HarnessInfraError("Session recall requires SESSIONS_ENABLED=true")
            project = await client.post("/api/v1/projects", json={
                "name": PROJECT, "description": "Session recall walkthrough", "project_type": "work",
            })
            project.raise_for_status()
            session = await client.post("/api/v1/sessions", json={
                **fixture["session"], "project_ids": [project.json()["id"]],
            })
            session.raise_for_status()
            records = await client.post(f"/api/v1/sessions/{session.json()['id']}/records",
                                        json={"records": fixture["records"]})
            records.raise_for_status()
            (self.run_dir / "recall-session-id").write_text(str(session.json()["id"]))

    async def seed_skills(self, skills_dir: Path, names: Iterable[str]) -> list[dict]:
        """Import skills and explicitly link their Markdown reference documents.

        This prepares the catalogue for testing; import_skill itself still accepts
        only SKILL.md text. Document titles preserve each skill-relative reference path.
        """
        seeded = []
        for name in names:
            skill_dir = skills_dir / name
            try:
                skill = await self.execute("import_skill", {
                    "skill_md_content": (skill_dir / "SKILL.md").read_text(encoding="utf-8"),
                })
                for reference in sorted((skill_dir / "references").rglob("*.md")):
                    relative_path = reference.relative_to(skill_dir).as_posix()
                    document = await self.execute("create_document", {
                        "title": f"{name}/{relative_path}",
                        "description": f"Reference instructions for the {name} skill.",
                        "content": reference.read_text(encoding="utf-8"),
                        "document_type": "markdown",
                        "filename": relative_path,
                    })
                    await self.execute("link_skill_to_document", {
                        "skill_id": skill["id"], "document_id": document["id"],
                    })
                seeded.append(skill)
            except Exception as exc:
                raise HarnessInfraError(f"seeding skill {name!r} failed: {exc}") from exc
        return seeded
