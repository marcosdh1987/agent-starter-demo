"""Console-script entry point for the HTTP server.

``API_HOST`` and ``API_PORT`` were declared in :class:`AgentConfig` and read by
nothing: the Dockerfile, ``make run-api`` and compose all hardcoded
``0.0.0.0:8008``. Two configuration fields that do not configure anything are a
documentation bug in a template, and this module is the fix.

.. code-block:: bash

    langchain-agent-api

``make run-api`` still calls uvicorn directly, because ``--reload`` is a
development concern that does not belong in the deployed entry point.
"""

import uvicorn

from agent_starter_demo.config import AgentConfig

# The app is addressed by import string rather than by object so uvicorn owns
# the import, which is what keeps `--workers` and `--reload` usable against the
# same target.
APP_IMPORT_STRING = "agent_starter_demo.interface.api.app:app"


def main() -> None:
    """Serve the FastAPI app on the configured host and port."""
    config = AgentConfig()
    uvicorn.run(APP_IMPORT_STRING, host=config.api_host, port=config.api_port)


if __name__ == "__main__":
    main()
