"""Prompt retrieval adapters.

Prompt *content* is domain (``langchain_agent.domain.prompts.defaults``); prompt
*loading* is infrastructure, because it talks to Langfuse over the network. This
is the cleanest genuine port/adapter pair in the codebase.
"""

from langchain_agent.infrastructure.prompts.loader import PromptLoader

__all__ = ["PromptLoader"]
