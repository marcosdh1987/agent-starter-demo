"""Prompt retrieval adapters.

Prompt *content* is domain (``agent_starter_demo.domain.prompts.defaults``); prompt
*loading* is infrastructure, because it talks to Langfuse over the network. This
is the cleanest genuine port/adapter pair in the codebase.
"""

from agent_starter_demo.infrastructure.prompts.loader import PromptLoader

__all__ = ["PromptLoader"]
