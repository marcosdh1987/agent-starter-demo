"""Review planning: who reviews, in how many passes, and why not the author.

The rule this package enforces mechanically is that the instance which produced
the work does not review it. Everything else here -- per-file passes, a cross-file
integration pass, finding merges -- follows from the same idea: a reviewer should
be looking at the artefact, not at its own reasoning.
"""
