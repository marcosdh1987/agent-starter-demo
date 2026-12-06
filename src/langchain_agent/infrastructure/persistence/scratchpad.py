"""Scratchpad files: notes that outlive the context window that wrote them.

A long investigation loses its early findings twice over — to summarisation,
which condenses them, and to the lost-in-the-middle effect, which buries them.
Writing them to a file sidesteps both: the note is retrieved by key when needed
rather than carried in context the whole time.

Two implementations, same port. The file-backed one is what an agent actually
uses; the in-memory one exists so tests and notebooks do not litter a temp
directory.

The path handling is deliberately strict. Keys come from model output, so a key
containing ``../`` would otherwise write outside the scratchpad directory.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

_SAFE_KEY = re.compile(r"^[A-Za-z0-9._-]+$")


def _validate_key(key: str) -> str:
    """Reject keys that could escape the scratchpad directory.

    Raises:
        ValueError: if the key is empty or contains anything but a safe filename.
    """
    cleaned = key.strip()
    if not cleaned:
        raise ValueError("A scratchpad key cannot be empty.")
    if not _SAFE_KEY.match(cleaned):
        raise ValueError(
            f"Unsafe scratchpad key '{key}'. Keys may contain letters, digits, "
            "dots, underscores and hyphens only."
        )
    if cleaned in {".", ".."}:
        raise ValueError(f"Unsafe scratchpad key '{key}'.")
    return cleaned


class FileScratchpadStore:
    """Scratchpad notes as files under one directory."""

    def __init__(self, root: Path | str) -> None:
        self._root = Path(root)
        self._root.mkdir(parents=True, exist_ok=True)

    def write(self, key: str, content: str) -> None:
        """Write a note, replacing any earlier one under the same key."""
        path = self._root / f"{_validate_key(key)}.md"
        path.write_text(content, encoding="utf-8")
        logger.debug("Scratchpad note written: %s", path.name)

    def read(self, key: str) -> str | None:
        """Return a note, or ``None`` if it was never written."""
        path = self._root / f"{_validate_key(key)}.md"
        if not path.is_file():
            return None
        return path.read_text(encoding="utf-8")

    def keys(self) -> list[str]:
        """Return every note key, sorted for a stable listing."""
        return sorted(path.stem for path in self._root.glob("*.md"))


class InMemoryScratchpadStore:
    """A scratchpad that leaves nothing on disk."""

    def __init__(self) -> None:
        self._notes: dict[str, str] = {}

    def write(self, key: str, content: str) -> None:
        """Write a note, replacing any earlier one under the same key."""
        self._notes[_validate_key(key)] = content

    def read(self, key: str) -> str | None:
        """Return a note, or ``None`` if it was never written."""
        return self._notes.get(_validate_key(key))

    def keys(self) -> list[str]:
        """Return every note key, sorted for a stable listing."""
        return sorted(self._notes)


__all__ = ["FileScratchpadStore", "InMemoryScratchpadStore"]
