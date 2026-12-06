"""Tests for the CI review renderer.

The renderer is advisory infrastructure: a malformed payload must produce a
readable summary, never a failed job.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

# `scripts/` is on sys.path via tests/conftest.py.
from render_review import load_findings, main, render


def _write(tmp_path: Path, payload: object) -> Path:
    path = tmp_path / "findings.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_no_findings_reads_as_a_clean_review():
    assert "No layer-boundary violations found" in render([])


def test_findings_are_ranked_most_severe_first():
    rendered = render(
        [
            {
                "file": "a.py",
                "line": 1,
                "severity": "low",
                "summary": "nit",
                "confidence": 0.9,
            },
            {
                "file": "b.py",
                "line": 2,
                "severity": "critical",
                "summary": "layer violation",
                "confidence": 0.5,
            },
        ]
    )

    assert rendered.index("layer violation") < rendered.index("nit")


def test_confidence_breaks_ties_within_a_severity():
    rendered = render(
        [
            {
                "file": "a.py",
                "line": 1,
                "severity": "high",
                "summary": "unsure",
                "confidence": 0.3,
            },
            {
                "file": "b.py",
                "line": 2,
                "severity": "high",
                "summary": "certain",
                "confidence": 0.95,
            },
        ]
    )

    assert rendered.index("certain") < rendered.index("unsure")


def test_the_summary_says_it_is_advisory():
    rendered = render(
        [
            {
                "file": "a.py",
                "line": 1,
                "severity": "high",
                "summary": "x",
                "confidence": 1.0,
            }
        ]
    )

    assert "make check" in rendered
    assert "Advisory" in rendered


def test_a_finding_renders_its_location_and_confidence():
    rendered = render(
        [
            {
                "file": "src/a.py",
                "line": 42,
                "severity": "high",
                "summary": "domain imports langgraph",
                "confidence": 0.8,
            }
        ]
    )

    assert "`src/a.py:42`" in rendered
    assert "80%" in rendered


def test_loading_a_well_formed_payload(tmp_path):
    path = _write(tmp_path, {"findings": [{"file": "a.py"}]})

    assert load_findings(path) == [{"file": "a.py"}]


def test_invalid_json_is_reported_by_path(tmp_path):
    path = tmp_path / "findings.json"
    path.write_text("not json", encoding="utf-8")

    with pytest.raises(ValueError, match="not valid JSON"):
        load_findings(path)


def test_a_payload_without_findings_names_the_missing_flag(tmp_path):
    path = _write(tmp_path, {"something_else": []})

    with pytest.raises(ValueError, match="--json-schema"):
        load_findings(path)


def test_findings_must_be_an_array(tmp_path):
    path = _write(tmp_path, {"findings": "oops"})

    with pytest.raises(ValueError, match="must be an array"):
        load_findings(path)


def test_a_broken_payload_does_not_fail_the_job(tmp_path, capsys, monkeypatch):
    """Advisory means advisory: a bad payload prints and exits zero."""
    path = tmp_path / "findings.json"
    path.write_text("not json", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["render_review.py", str(path)])

    assert main() == 0
    assert "Could not read findings" in capsys.readouterr().out


def test_a_missing_file_does_not_fail_the_job(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(
        sys, "argv", ["render_review.py", str(tmp_path / "absent.json")]
    )

    assert main() == 0


def test_wrong_usage_is_a_usage_error(capsys, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["render_review.py"])

    assert main() == 2
    assert "usage:" in capsys.readouterr().err


def test_the_happy_path_prints_the_table(tmp_path, capsys, monkeypatch):
    path = _write(
        tmp_path,
        {
            "findings": [
                {
                    "file": "a.py",
                    "line": 1,
                    "severity": "high",
                    "summary": "x",
                    "confidence": 1.0,
                }
            ]
        },
    )
    monkeypatch.setattr(sys, "argv", ["render_review.py", str(path)])

    assert main() == 0
    assert "Claude architecture review" in capsys.readouterr().out
