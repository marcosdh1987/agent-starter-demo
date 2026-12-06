"""CLI entry point.

Usage
-----
The blocks below are shell, not Python: they are tagged ``code-block:: bash``
because ruff's ``docstring-code-format`` parses a bare ``::`` block as Python and
would happily reformat ``--interactive`` into ``- -interactive``.

Single question mode:

.. code-block:: bash

    langchain-agent --question "What is the Eiffel Tower?"

Interactive (REPL) mode:

.. code-block:: bash

    langchain-agent --interactive

The service contract, from a shell:

.. code-block:: bash

    langchain-agent --list-capabilities
    langchain-agent --capability answer_question \
        --arguments '{"question": "What is the Eiffel Tower?"}'

Both print JSON, and an invocation that fails exits non-zero, so the CLI is
scriptable. It reaches the same ``Agent.manifest()`` and ``Agent.invoke()`` the
HTTP API does — this module is a transport, not a second implementation.

Or via the Makefile:

.. code-block:: bash

    make run-question
    make run-interactive
"""

import argparse
import json
import logging
import sys

from agent_starter_demo.agent import Agent
from agent_starter_demo.application.capability_service import envelope_from_error
from agent_starter_demo.config import AgentConfig
from agent_starter_demo.domain.service_contract import (
    CapabilityArgumentError,
    CapabilityRequest,
    UnknownCapabilityError,
)
from agent_starter_demo.domain.tools.errors import ResultStatus
from agent_starter_demo.infrastructure.tools.dynamic import load_dynamic_tools
from agent_starter_demo.infrastructure.tools.providers import bootstrap_tools_sync

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    """Create and return the CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="LangChain/LangGraph Agent CLI",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--question",
        metavar="TEXT",
        help="Run the agent with a single question and exit.",
    )
    group.add_argument(
        "--interactive",
        action="store_true",
        help="Start an interactive REPL session.",
    )
    # Members of the same required group, so exactly one of the four modes is
    # chosen and every existing invocation keeps working unchanged.
    group.add_argument(
        "--capability",
        metavar="NAME",
        help="Invoke one capability and print the result envelope as JSON.",
    )
    group.add_argument(
        "--list-capabilities",
        action="store_true",
        help="Print this agent's service manifest as JSON and exit.",
    )
    parser.add_argument(
        "--arguments",
        metavar="JSON",
        default="{}",
        help="JSON object of arguments for --capability.",
    )
    return parser


def _warn_if_escalated(answer: object) -> None:
    """Tell the user when the answer is not a complete one.

    A turn truncated at ``max_tokens`` or refused carries ``escalated=True``;
    printing it bare would present half an answer as though it were whole.
    """
    if getattr(answer, "escalated", False):
        stop_reason = getattr(answer, "stop_reason", "") or "unknown"
        print(  # noqa: T201
            f"⚠️  Incomplete answer (stop_reason={stop_reason}). "
            "The model was cut off or declined; do not treat this as final.",
            file=sys.stderr,
        )


def run_interactive(agent: Agent, *, thread_id: str = "cli") -> None:
    """Run a read-eval-print loop that remembers the conversation.

    Every turn shares one ``thread_id``, so the second question can refer to the
    first. With ``CHECKPOINTER=none`` the agent is stateless and the loop still
    works -- each turn simply starts fresh, as it always did.
    """
    print("\n🤖  LangChain Agent - interactive mode")  # noqa: T201
    print("    Type 'exit' or 'quit' to stop.\n")  # noqa: T201
    while True:
        try:
            question = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye!")  # noqa: T201
            break
        if not question:
            continue
        if question.lower() in {"exit", "quit"}:
            print("Goodbye!")  # noqa: T201
            break
        try:
            answer = agent.run(question, thread_id=thread_id)
            print(f"\nAgent: {answer}\n")  # noqa: T201
            _warn_if_escalated(answer)
        except Exception as exc:
            print(f"\n⚠️  Error: {exc}\n", file=sys.stderr)  # noqa: T201


def load_tools(config: AgentConfig) -> list:
    """Build the CLI's tools, degrading to the local ones when a remote fails.

    ``MCP_FAIL_FAST`` decides whether an unreachable server or peer is fatal.
    The API has honoured that flag since it existed; this path used to ignore it
    and let the exception escape as a traceback, which made the flag mean two
    different things depending on how the agent was started.
    """
    try:
        return bootstrap_tools_sync(
            config,
            # Shared with the API and the Studio entrypoint, so every process
            # binds the same toolset from the same configuration.
            async_loader=load_dynamic_tools,
            include_default_tools=True,
        )
    except Exception:
        if config.mcp_fail_fast:
            logger.exception("Failed to load MCP tools with fail-fast enabled.")
            raise
        logger.exception("Failed to load MCP tools. Falling back to local tools.")
        return bootstrap_tools_sync(config, include_default_tools=True)


def _parse_arguments(parser: argparse.ArgumentParser, raw: str) -> dict:
    """Decode ``--arguments``, failing with a usage error rather than a traceback."""
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        parser.error(f"--arguments is not valid JSON: {exc}")
    if not isinstance(parsed, dict):
        parser.error("--arguments must be a JSON object.")
    return parsed


def _print_json(payload: object) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False))  # noqa: T201


def main() -> None:
    """CLI entrypoint."""
    parser = build_parser()
    args = parser.parse_args()

    # argparse cannot express "--arguments requires --capability", so the
    # dependency is checked here and reported the same way it would be.
    if args.arguments != "{}" and not args.capability:
        parser.error("--arguments is only meaningful with --capability.")

    config = AgentConfig()

    if args.list_capabilities:
        # No tool loading: the manifest does not depend on tools, and paying an
        # MCP round trip to print a list of names would be a poor trade.
        _print_json(Agent(config=config, tools=[]).manifest().to_api_dict())
        return

    tools = load_tools(config)

    # Injected explicitly rather than read back from a process-wide registry.
    agent = Agent(config=config, tools=tools)

    if args.capability:
        arguments = _parse_arguments(parser, args.arguments)
        request = CapabilityRequest(capability=args.capability, arguments=arguments)
        try:
            envelope = agent.invoke(request)
        except (UnknownCapabilityError, CapabilityArgumentError) as exc:
            envelope = envelope_from_error(exc, attempted=args.capability)

        _print_json(envelope.model_dump(mode="json"))
        if envelope.status is ResultStatus.ERROR:
            # A CLI called from a shell script needs the exit code, not only
            # the body -- `set -e` cannot read JSON.
            sys.exit(1)
    elif args.question:
        answer = agent.run(args.question)
        print(answer)  # noqa: T201
        _warn_if_escalated(answer)
    else:
        run_interactive(agent)


if __name__ == "__main__":
    main()
