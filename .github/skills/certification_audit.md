---
name: certification_audit
description: Use when auditing this repository against the Claude Certified Architect — Foundations syllabus — verifies that every exam objective maps to a live module, a passing test, and a notebook section, and reports the gaps. Runs in a forked context so the audit does not inherit the implementing session's assumptions.
context: fork
allowed-tools: Read, Grep, Glob, Bash(make check:*), Bash(uv run pytest:*)
argument-hint: "[domain code: D1 | D2 | D3 | D4 | D5 | all]"
---

# Skill: certification_audit

## Purpose

Check that `docs/certification-map.md` still tells the truth: that every exam
objective it claims to cover is backed by a module that exists, a test that
passes, and a notebook section that teaches it.

This skill declares `context: fork` for a reason that is itself exam material
(D3.9). The session that wrote a module carries the reasoning that produced it,
and that reasoning is exactly what an audit has to doubt. A forked context starts
from the artefacts instead of from the intent — the same argument
`domain/review/passes.assert_independent` makes in code.

## Required Input

- A domain code (`D1` … `D5`) or `all`. Default to `all` when unspecified.

## Procedure

1. **Read the claims.** Parse the objective tables in
   `docs/certification-map.md` for the requested domain. Each row claims a
   module, and most claim a test.
2. **Check each module exists.** A row pointing at a path that is not on disk is
   the highest-severity finding: the map is lying, not merely stale.
3. **Check the objective codes match the code.** Every `Objective.code` in
   `learning/catalog.py` must appear in the map, and the
   map must invent none that the catalogue does not define.
4. **Run the named tests.** `uv run pytest <path> -q` per claimed test file. A
   claimed test that does not exist or does not pass invalidates the row.
5. **Check the notebook sections.** Confirm the notebook named for the domain
   exists and contains a section tagged with each objective code.
6. **Report gaps, do not fix them.** An audit that edits what it is auditing has
   stopped being an audit.

## Output Format

A table, most severe first:

| Objective | Claim | Status | Evidence |
|---|---|---|---|
| D1.1 | `domain/orchestration/loop.py` | OK | 14 tests pass |
| D2.8 | *(phase 5)* | PENDING | Not yet implemented; map says so |
| D4.2 | `domain/prompts/…` | **BROKEN** | Module does not exist |

Then a one-paragraph summary naming the count of OK / PENDING / BROKEN rows.

`PENDING` is not a failure. The map marks unimplemented objectives explicitly,
and an honest gap is the correct state for work that has not been done. `BROKEN`
means the map claims something untrue, and that is what this skill exists to
catch.

## Constraints

- **Read-only.** The allow-list permits `make check` and `pytest` and nothing
  that writes. Do not edit the map, the modules, or the notebooks.
- **Do not invent coverage.** Scenario 8 of the exam has no published content;
  `learning/catalog.py` records it with an empty domain tuple. Report it as
  undocumented, never as a gap to fill.
- **Cite paths.** Every finding names the file and, where useful, the line.

## Related

- `docs/certification-map.md` — the claims under audit
- `learning/catalog.py` — the objective catalogue
- `.github/skills/verify_changes.md` — the general quality gate, which this
  complements rather than replaces
