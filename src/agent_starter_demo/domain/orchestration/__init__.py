"""Agent-loop and multi-agent orchestration policy, as pure functions.

What belongs here is the *decision*: given a stop reason, what should the loop do
next; given a task, is its prompt self-contained. What does not belong here is the
execution — spawning a subagent or routing a graph edge needs the framework and
therefore lives in ``infrastructure``.
"""
