"""Deterministic policy: the decisions a prompt must not be trusted to make.

This package is the exam's *programmatic enforcement* side. A prompt asking the
model to verify identity before issuing a refund buys probabilistic compliance;
a precondition that refuses the call buys a guarantee. Everything here is a pure
function over primitives, so the guarantee is testable without a model.

The hook that *runs* these decisions needs LangGraph and lives in
``infrastructure/graph/hooks.py``.
"""
