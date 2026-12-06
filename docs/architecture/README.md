# Architecture

Version-controlled architecture documentation for this repository, in Markdown
and Mermaid so it renders on GitHub and in Obsidian alike.

The dated documents (baseline, backlog, roadmap, plans, footprint) were
inherited from the template this repository was generated from. Their
measurements and commit references were taken there, and where they say "the
template" they mean this codebase. This repository installs one graph, the
tool loop without a critic.

| Document | What it answers |
|---|---|
| [baseline.md](baseline.md) | T0: what works today, verified; why Studio broke; latent defects with reproductions |
| [as-is.md](as-is.md) | Diagrams 1–8: context, containers, layer boundaries, invocation, agent-to-agent, persistence, observability |
| [agent-graphs.md](agent-graphs.md) | Diagram 4: the installed agent graph, **generated** from the compiled graph (`make graph-export`) |
| [to-be.md](to-be.md) | Diagrams 9–11 (proposed): autonomous runtime, event & visualization pipeline, interop & deployment |
| [roadmap.md](roadmap.md) | Milestones T0–T8 with designs and exit criteria |
| [backlog.md](backlog.md) | Prioritised defects and debt, with evidence |
| [footprint.md](footprint.md) | Measured install size, startup time, memory and loaded dependencies of a default agent (`make footprint`) |
| [implementation-plan.md](implementation-plan.md) | The order to build profiles, authenticated APIs, distributed observability and proactive execution, in reviewable changes |
| [dependency-upgrade-plan.md](dependency-upgrade-plan.md) | B-07: what resolves, what was tested, and the four-step upgrade to a supported Studio runtime |
| [technology-assessment.md](technology-assessment.md) | LangGraph Studio, Langfuse, OTel, Phoenix, NVIDIA NeMo, A2A/MCP: comparison and recommendations |

Related decisions: ADR-0010 (Studio), ADR-0011 (execution events & inspector),
ADR-0012 (OTel, proposed), ADR-0013 (proactive runtime, proposed), ADR-0014
(runtime skills), ADR-0015 (conversation isolation), ADR-0016 (usage levels),
all in `docs/adr/`. User guides: `docs/usage-levels.md`,
`docs/langgraph-studio.md`, `docs/agent-inspector.md`, `docs/runtime-skills.md`.

## Rules these documents follow

- **AS-IS means the code.** Each AS-IS diagram was drawn from the source with
  `path:line` evidence and checked against runtime behaviour where possible.
  Known defects are drawn in, tagged `B-nn`, not left out.
- **Proposed is labelled.** Everything in `to-be.md` that does not exist yet
  is coloured amber, and its text says "proposed".
- **Graphs are generated, never drawn.** The graph-shape diagram is produced
  from `graph.get_graph()`, and `tests/test_graph_export.py` fails when it
  drifts. Other diagrams are hand-written because no single object holds their
  truth, so they carry a date and are re-verified when the components they
  show change.
- **Domain-agnostic.** No reference implementation (for example, the Intelligent
  Control Room) is modelled here; it lives in its own repository.

## Regenerating

```bash
make graph-export          # rewrite agent-graphs.md from the compiled graph
make graph-export CHECK=1  # fail if it is stale (what the test does)
```
