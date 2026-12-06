"""Interface layer: delivery adapters (HTTP API, CLI).

Import rule
-----------
May import: every other layer. Nothing may import *it*.

This layer owns transport concerns only — request and response schemas, routing,
argument parsing, process lifecycle. Business decisions belong in
``agent_starter_demo.application``; if a handler starts making them, that logic is
in the wrong place.
"""
