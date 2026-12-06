"""Shared pytest configuration.

Puts the package root (``src/``) on ``sys.path`` so the suite runs under a bare
``pytest`` as well as under the Makefile targets, which set ``PYTHONPATH``
themselves.

``examples/`` and ``scripts/`` are added as well, so the runnable examples and
the repository's own tooling can be imported and tested like the rest of the
code. An example that does not run is worse than no example.

The repository root is added too, for ``observability/``, the delivery-telemetry
emitter, which lives outside ``src/`` because it is not part of the agent
package. The shadowing risk the root carries is small: the top-level
importables (``examples``, ``scripts``, ``observability``) have names nothing in
the package uses.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = REPO_ROOT / "src"
EXAMPLES_ROOT = REPO_ROOT / "examples"
SCRIPTS_ROOT = REPO_ROOT / "scripts"

for root in (SRC_ROOT, EXAMPLES_ROOT, SCRIPTS_ROOT, REPO_ROOT):
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
