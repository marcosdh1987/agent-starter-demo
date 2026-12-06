"""One agent calling another over HTTP.

This is the whole of agent-to-agent communication in this template. A peer is a
base URL; you read what it can do from ``GET /capabilities`` and you ask it to
do one of those things with ``POST /invoke``. There is no registry, no broker
and no discovery protocol — under Docker Compose a service *name* is a hostname,
so ``http://trello-agent:8008`` already resolves.

The caller never imports the callee. It knows a URL and a capability name, which
is exactly the amount of coupling a network of independently deployed agents can
afford.

Run it against a live agent::

    make dc-agents-up
    uv run python examples/agent_network.py http://localhost:8011
    uv run python examples/agent_network.py http://localhost:8011 \
        answer_question '{"question": "What is the Eiffel Tower?"}'

With no capability it prints the peer's manifest and stops — which is how you
find out what to ask for.

For the *agentic* version of this — a peer's capabilities becoming tools your
model can choose from — you do not need this file at all. Set ``PEER_AGENTS_JSON``
and ``build_remote_agent_tools`` does it at startup; see docs/agent-network.md.
"""

from __future__ import annotations

import json
import sys

from agent_starter_demo.infrastructure.tools.remote_agent import RemoteAgentClient


def describe(client: RemoteAgentClient) -> dict:
    """Print what the peer says it can do, and return it."""
    manifest = client.manifest()
    print(f"\n{manifest['name']} v{manifest['version']}")
    print(f"  {manifest.get('description', '')}\n")

    for capability in manifest.get("capability_details", []):
        required = ", ".join(capability.get("required_arguments") or ()) or "-"
        print(f"  {capability['name']}({required})")
        print(f"      {capability['summary']}")
    print()
    return manifest


def call(client: RemoteAgentClient, capability: str, arguments: dict) -> int:
    """Invoke one capability and print the envelope. Returns an exit code.

    Note what is *not* here: no retry, no back-off, no status-code branching.
    The envelope already says whether the failure is worth retrying, and the
    caller decides — this example just reports it.
    """
    envelope = client.invoke(capability, arguments)
    print(json.dumps(envelope.model_dump(mode="json"), indent=2, ensure_ascii=False))

    if envelope.status.value == "error":
        hint = "retryable" if envelope.is_retryable else "not retryable"
        print(f"\n{capability} failed ({envelope.error_category}, {hint}).")
        return 1
    return 0


def main() -> int:
    """Describe a peer, and optionally invoke one of its capabilities."""
    if len(sys.argv) < 2:
        print(__doc__)
        return 2

    base_url = sys.argv[1]
    client = RemoteAgentClient(base_url)
    manifest = describe(client)

    if len(sys.argv) < 3:
        return 0

    capability = sys.argv[2]
    arguments = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}

    # Checked here so a typo costs a local error rather than a round trip. The
    # peer would refuse it with a 404 anyway -- this is a courtesy, not the
    # enforcement, and the peer remains the authority on what it offers.
    if capability not in manifest.get("capabilities", []):
        offered = ", ".join(manifest.get("capabilities", [])) or "none"
        print(f"'{capability}' is not offered by {manifest['name']}. Try: {offered}")
        return 2

    return call(client, capability, arguments)


if __name__ == "__main__":
    sys.exit(main())


__all__ = ["call", "describe", "main"]
