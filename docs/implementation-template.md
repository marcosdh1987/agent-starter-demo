# Implementation Documentation Template

Use this template when implementing and testing new changes.

## Summary

- Change name:
- Date:
- Author:

## Scope

- Problem addressed:
- Files/modules changed:
- Out of scope:

## Implementation Details

- Architectural decisions:
  - Pattern selected: `LLM graph` or `deterministic workflow` (or hybrid)
  - Boundary enforcement between `graph/` and `workflows/`
  - Startup loading strategy for tools (`runtime resolver` / `async preload`)
- Main code changes:
- Trade-offs:

## Validation

- Commands executed:
  - `make format`
  - `make fix`
  - `make test`
- Test result summary:
- Lint/security notes:

## Risks and Rollback

- Known risks:
- Rollback approach:

## Next Steps

- Follow-up tasks:
- Optional improvements:
