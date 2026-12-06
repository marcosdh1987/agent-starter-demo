# ADR-0016: Describe progressive complexity as three usage levels, not three frameworks

- **Status:** Accepted
- **Date:** 2026-11-30
- **Deciders:** Marcos Soto
- **Related:** `docs/usage-levels.md`, `docs/architecture/footprint.md`,
  `docs/building-your-agent.md`, ADR-0005, ADR-0012, ADR-0013, ADR-0014,
  `tests/test_default_footprint.py`

## Context

The template now carries an inspector, runtime skills, peer-agent tools and
designs for profiles, schedules, OpenTelemetry and A2A. It must stay as usable
for a single-purpose agent as for an autonomous one. The risk is not any one
feature. It is that the default path slowly starts to import, configure or
require what only an advanced agent uses.

"Opt-in" was already the rule, stated as a count of imported modules. A count
does not catch the costs that matter. Measured on 2026-11-30, a default agent
imported the Langfuse SDK with tracing off, which accounted for about 40% of
import time and 20 MB of memory, while the module count of this package stayed
correct.

## Decision

1. **Three named usage levels**: simple, specialized and autonomous. They are
   composition and deployment profiles of one package. No code branches on a
   level; a level is the set of opt-in capabilities a deployment enabled.
2. **The default path is held to a measured contract**, not a module count:
   a default `Agent` builds and runs with every outbound socket refused, and
   imports no observability SDK, MCP client, web framework, scheduler or
   notebook tooling. `tests/test_default_footprint.py` checks it in a fresh
   interpreter. `make footprint` reports size, time and memory.
3. **Capabilities are enabled by configuration and wired by explicit
   composition.** Settings cover deployment choices. Anything that needs an
   object is passed to `Agent(...)` or built in `agent.py`. No plugin loader.
4. **Optional SDKs are imported where they are used.** An adapter for an
   optional backend imports its SDK when the backend is enabled, not at module
   import.
5. **The three blueprints stay**, as the shape axis. Levels are the capability
   axis; any blueprint can be used at any level it can express.
6. **Splitting the base dependencies into extras is planned separately.** It is
   the only part of progressive adoption that changes what an existing derived
   project gets from an install, so it ships with a migration note.

## Consequences

- A contributor adding an advanced capability has a test that fails if the
  capability leaks into the default path.
- `docs/usage-levels.md` gives a new user one page that says what they need at
  their level and what they can ignore.
- Lazy imports move an `ImportError` for a missing optional package from
  startup to first use. Each adapter already degrades with a message naming
  what to install, so the failure stays readable.
- Install size is unchanged by this decision: about 200 MB against about 35 MB
  for a one-provider core. Backlog B-23 tracks the extras split.

## Alternatives considered

- **Separate packages per level** (`agent-core`, `agent-autonomous`). Three
  release trains and a migration between them for a project that grows. The
  levels are meant to be a slope, not steps with a wall between them.
- **A `LEVEL=simple|specialized|autonomous` setting.** It would bundle
  unrelated choices: a specialized agent may want SQLite and no inspector. It
  would also put a branch on the level into the composition root.
- **Keep the module-count rule alone.** It was true and it missed the Langfuse
  import, because the cost was in third-party modules.
