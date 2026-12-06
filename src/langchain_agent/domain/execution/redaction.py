"""Payload capture with redaction on by default.

An inspector that records tool arguments and model output is also a store of
whatever users typed and whatever credentials leaked into a prompt. So capture
is a policy with three levels, and redaction applies at every level:

- ``none``    — structure only: lengths and types, no content at all.
- ``preview`` — content, redacted, truncated. The default.
- ``full``    — content, redacted, untruncated. For local debugging only.

Redaction is a best-effort denylist — secret-looking keys and token-shaped
strings — not a guarantee. It reduces the blast radius of a capture; it does
not make a capture safe to share, which is why ``none`` exists.
"""

from __future__ import annotations

import re
from enum import Enum
from typing import Final

from pydantic import JsonValue

REDACTED: Final = "[REDACTED]"
DEFAULT_PREVIEW_CHARS: Final = 280
_MAX_DEPTH: Final = 6
_MAX_ITEMS: Final = 50


class CaptureMode(str, Enum):
    """How much payload content an execution event may carry."""

    NONE = "none"
    PREVIEW = "preview"
    FULL = "full"


# Key names whose values are never recorded, at any capture level.
_SECRET_KEY = re.compile(
    r"(pass(word|wd)?|secret|token|api[_-]?key|authori[sz]ation|cookie|"
    r"credential|private[_-]?key|session[_-]?key)",
    re.IGNORECASE,
)

# Token shapes common enough to be worth masking inside free text.
_SECRET_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
        re.DOTALL,
    ),
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"),  # OpenAI / Anthropic style keys
    re.compile(r"\b(pk|sk)-lf-[A-Za-z0-9-]{8,}"),  # Langfuse keys
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),  # AWS access key ids
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),  # GitHub tokens
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"),  # Google API keys
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),  # Slack tokens
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),  # JWT
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"(?<=://)[^/\s:@]+:[^/\s@]+(?=@)"),  # user:password@ in URLs
)

# `secret_key=abc`, `"api_key": "abc"`, `password: abc` inside free text: the
# dict-key rule above cannot see these once a payload has been serialised.
_SECRET_ASSIGNMENT = re.compile(
    r"""(?ix)
    (["']?)                                   # optional opening quote of the key
    ([\w-]*(?:pass(?:word|wd)?|secret|token|api[_-]?key|authori[sz]ation|
       cookie|credential|private[_-]?key|session[_-]?key)[\w-]*)
    \1                                        # matching closing quote
    (\s*[:=]\s*)
    (["']?)                                   # optional opening quote of the value
    ([^"'\s,;&}]+)                            # the value
    """
)


def redact_text(
    text: str,
    mode: CaptureMode = CaptureMode.PREVIEW,
    *,
    limit: int = DEFAULT_PREVIEW_CHARS,
) -> str | None:
    """Return ``text`` as the capture mode allows, or ``None`` for ``none``."""
    if mode is CaptureMode.NONE:
        return None
    masked = text
    for pattern in _SECRET_PATTERNS:
        masked = pattern.sub(REDACTED, masked)
    masked = _SECRET_ASSIGNMENT.sub(
        lambda m: f"{m.group(1)}{m.group(2)}{m.group(1)}{m.group(3)}{m.group(4)}{REDACTED}",
        masked,
    )
    if mode is CaptureMode.PREVIEW and len(masked) > limit:
        hidden = len(masked) - limit
        return f"{masked[:limit]}… (+{hidden} chars)"
    return masked


def redact_value(
    value: object,
    mode: CaptureMode = CaptureMode.PREVIEW,
    *,
    limit: int = DEFAULT_PREVIEW_CHARS,
    _depth: int = 0,
) -> JsonValue:
    """Return a JSON-safe, redacted rendering of an arbitrary value.

    Dict keys that look like secrets have their values replaced whatever the
    mode. Under ``none`` every leaf becomes a type-and-size description, so the
    shape of a tool call stays inspectable while its content does not.
    """
    if _depth >= _MAX_DEPTH:
        return "…"
    if isinstance(value, dict):
        rendered: dict[str, JsonValue] = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= _MAX_ITEMS:
                rendered["…"] = f"+{len(value) - _MAX_ITEMS} keys"
                break
            name = str(key)
            if _SECRET_KEY.search(name):
                rendered[name] = REDACTED
            else:
                rendered[name] = redact_value(
                    item, mode, limit=limit, _depth=_depth + 1
                )
        return rendered
    if isinstance(value, list | tuple):
        items: list[JsonValue] = [
            redact_value(item, mode, limit=limit, _depth=_depth + 1)
            for item in list(value)[:_MAX_ITEMS]
        ]
        if len(value) > _MAX_ITEMS:
            items.append(f"+{len(value) - _MAX_ITEMS} items")
        return items
    if value is None or isinstance(value, bool | int | float):
        return value if mode is not CaptureMode.NONE else type(value).__name__
    text = value if isinstance(value, str) else repr(value)
    if mode is CaptureMode.NONE:
        return f"<{type(value).__name__}, {len(text)} chars>"
    return redact_text(text, mode, limit=limit)


__all__ = [
    "DEFAULT_PREVIEW_CHARS",
    "REDACTED",
    "CaptureMode",
    "JsonValue",
    "redact_text",
    "redact_value",
]
