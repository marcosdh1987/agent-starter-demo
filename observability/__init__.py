"""Engineering Delivery Observatory — how software is delivered.

Observes the *delivery process*: how work flows from a branch to a merge, how
often local verification passes, how large the resulting changes are — with
observed AI assistance as an explanatory dimension rather than the subject.

This package is a bounded context deliberately kept outside the agent package
under ``src/``, and it imports nothing from it. It does not instrument the agent
it happens to live next to; Langfuse owns that plane.

Layers, mirroring the repository's clean-architecture convention:

- ``domain``       — the evidence contract and the work-unit fold. stdlib + pydantic.
- ``client``       — git evidence, AI observations, sinks, and the manual fallback.
- ``collector``    — FastAPI ingestion and PostgreSQL persistence.
- ``provisioning`` — Metabase bootstrap.

See ``docs/engineering-delivery-observatory.md``.
"""
