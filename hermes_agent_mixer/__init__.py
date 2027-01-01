"""Agent Mixer - a mixing desk for how much a coding agent may change.

Hermes plugin (``/mixer`` plus ``pre_tool_call`` / ``pre_llm_call`` hooks) and a harness-agnostic
``agent-mixer`` CLI for Claude Code, Codex and Gemini CLI. The CLI is standard library only.

The Hermes declarations live in ``hermes_agent_mixer.hermes.plugin`` (the ``hermes_agent.plugins``
entry point), so the CLI never imports Hermes.
"""

__version__ = "0.3.0"
