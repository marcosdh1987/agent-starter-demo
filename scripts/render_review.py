"""Render headless review findings as a GitHub step summary.

Reads the JSON that `claude -p --output-format json --json-schema` produced and
prints Markdown. Kept separate from the workflow so the rendering is testable and
so a malformed payload produces a readable message rather than a YAML traceback.

The findings arrive unfiltered on purpose: the reviewer was told to report
everything, including what it is unsure about, because asking a model to filter
by severity while it searches measurably lowers recall. Ranking happens here,
after the fact.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}
SEVERITY_ICON = {
    "critical": "🔴",
    "high": "🟠",
    "medium": "🟡",
    "low": "⚪",
}


def load_findings(path: Path) -> list[dict[str, Any]]:
    """Read the findings array, tolerating a payload that is not what we asked for.

    Raises:
        ValueError: if the file is not JSON or does not carry a findings array.
    """
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path} is not valid JSON: {exc}") from exc

    if not isinstance(payload, dict) or "findings" not in payload:
        raise ValueError(
            f"{path} has no 'findings' key. The --json-schema constraint should "
            "have made this impossible; check that the flag was passed."
        )

    findings = payload["findings"]
    if not isinstance(findings, list):
        raise ValueError(f"{path}: 'findings' must be an array.")
    return findings


def render(findings: list[dict[str, Any]]) -> str:
    """Render findings as Markdown, most severe first."""
    if not findings:
        return "## Claude architecture review\n\nNo layer-boundary violations found."

    ranked = sorted(
        findings,
        key=lambda f: (
            SEVERITY_ORDER.get(str(f.get("severity", "low")), 3),
            -float(f.get("confidence", 0)),
        ),
    )

    lines = [
        "## Claude architecture review",
        "",
        f"{len(ranked)} finding(s), most severe first. Advisory only — "
        "`make check` is the gate.",
        "",
        "| | Severity | Location | Finding | Confidence |",
        "|---|---|---|---|---|",
    ]
    for finding in ranked:
        severity = str(finding.get("severity", "low"))
        icon = SEVERITY_ICON.get(severity, "⚪")
        location = f"`{finding.get('file', '?')}:{finding.get('line', '?')}`"
        confidence = float(finding.get("confidence", 0))
        lines.append(
            f"| {icon} | {severity} | {location} | "
            f"{finding.get('summary', '')} | {confidence:.0%} |"
        )
    return "\n".join(lines)


def main() -> int:
    """Entry point. Returns a shell exit status."""
    if len(sys.argv) != 2:
        print("usage: render_review.py <findings.json>", file=sys.stderr)
        return 2

    try:
        findings = load_findings(Path(sys.argv[1]))
    except (OSError, ValueError) as exc:
        # A broken payload must not fail the job: this step is advisory.
        print(f"## Claude architecture review\n\nCould not read findings: {exc}")
        return 0

    print(render(findings))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
