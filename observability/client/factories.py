"""Wiring: one resolved context, three collaborators.

Every entry point — the git hook, the Claude Code hook, the manual CLI — goes
through here, which is what guarantees they all derive the same work-unit id
for the same branch.
"""

from __future__ import annotations

from pathlib import Path

from observability.client import git
from observability.client.ai_sessions import AiSessionRecorder
from observability.client.config import ClientConfig, load_config
from observability.client.context import RepoContext, resolve_context
from observability.client.lifecycle import WorkUnitLifecycle
from observability.client.sinks import TelemetrySink, build_sink
from observability.client.snapshot import BranchSnapshotter
from observability.client.state import LocalState, SnapshotState


class ClientBundle:
    """Everything a command needs, built once."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.config: ClientConfig = load_config(
            repository=git.repository_name(root),
            organization_hint=git.organization_hint(root),
            root=root,
        )
        self.context: RepoContext = resolve_context(root, self.config)
        self.sink: TelemetrySink = build_sink(self.config)

    def lifecycle(self) -> WorkUnitLifecycle:
        return WorkUnitLifecycle(
            context=self.context,
            config=self.config,
            state=LocalState(self.root),
            sink=self.sink,
        )

    def snapshotter(self) -> BranchSnapshotter:
        return BranchSnapshotter(
            context=self.context,
            organization=self.config.organization,
            project=self.config.project,
            state=SnapshotState(self.root),
            sink=self.sink,
        )

    def recorder(self) -> AiSessionRecorder:
        return AiSessionRecorder(
            context=self.context,
            organization=self.config.organization,
            project=self.config.project,
            sink=self.sink,
        )


def build_bundle(root: Path | None = None) -> ClientBundle:
    return ClientBundle(root or Path.cwd())
