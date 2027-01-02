"""Drive the SDK declarations the way Hermes does, through a FakeCtx that keeps hooks and commands by name.

The hooks take the old keyword form the tests are written in and answer with the directive dicts they
compare, but every call goes through the declared SDK callback with an SDK-shaped context and event.
"""
from __future__ import annotations

import contextlib
import os
from pathlib import Path
from types import SimpleNamespace

from hermes_sdk.hooks import RequestApproval

from hermes_agent_mixer.hermes import plugin as mixer


def _session_env(name: str) -> str:
    """The value Hermes puts on a command or session context: the bound session var, else the process env."""
    try:
        from gateway.session_context import get_session_env
    except ImportError:
        return os.environ.get(name, "")
    return str(get_session_env(name) or "")


def call_for(ctx) -> SimpleNamespace:
    """The context Hermes hands one call: this profile's services and the calling session."""
    home = Path(os.environ["HERMES_HOME"])
    key = _session_env("HERMES_SESSION_KEY")
    return SimpleNamespace(
        services=SimpleNamespace(
            settings=SimpleNamespace(get=ctx.get_config, set=getattr(ctx, "set_config", None)),
            data_dir=home / "plugin-data" / "hermes-agent-mixer",
        ),
        session_id=_session_env("HERMES_SESSION_ID"),
        session_key=key,
        session=SimpleNamespace(key=key, cwd=""),
    )


@contextlib.contextmanager
def serving(ctx):
    """Run plugin internals as part of a Hermes call."""
    with mixer._serving(call_for(ctx)):
        yield


def _event(kwargs: dict, *fields: str) -> SimpleNamespace:
    return SimpleNamespace(**{field: kwargs.get(field) for field in fields})


def wire(ctx):
    """Fill ``ctx.hooks``, ``ctx.commands`` and ``ctx.unload_callbacks`` from the declarations."""

    def pre_tool_call(**kwargs):
        answer = mixer._before_call(call_for(ctx), _event(kwargs, "tool_name", "args", "task_id", "session_id"))
        if answer is None:
            return None
        if isinstance(answer, RequestApproval):
            return {"action": "approve", "message": answer.message, "rule_key": answer.rule_key}
        return {"action": "block", "message": answer.message}

    def post_tool_call(**kwargs):
        mixer._after_call(call_for(ctx), _event(kwargs, "tool_name", "task_id", "result"))

    def pre_llm_call(**kwargs):
        event = _event(kwargs, "session_id", "task_id", "turn_id", "parent_session_id")
        answer = mixer._before_turn(call_for(ctx), event)
        return None if answer is None else {"context": answer.text}

    def subagent_start(**kwargs):
        mixer._child_started(call_for(ctx), _event(kwargs, "parent_session_id", "child_session_id"))

    def subagent_stop(**kwargs):
        mixer._child_stopped(call_for(ctx), _event(kwargs, "child_session_id"))

    (declared,) = [item for item in mixer.plugin.extensions if type(item).__name__ == "SlashCommand"]
    ctx.hooks = {"pre_tool_call": [pre_tool_call], "post_tool_call": [post_tool_call],
                 "pre_llm_call": [pre_llm_call], "subagent_start": [subagent_start],
                 "subagent_stop": [subagent_stop]}
    ctx.commands = {declared.name: {
        "handler": lambda raw="": mixer._slash(call_for(ctx), raw),
        "description": declared.description, "args_hint": declared.args_hint,
    }}
    ctx.unload_callbacks = [mixer._on_unload]
    # Tests also call plugin internals directly; serve them as this profile, outside any session.
    mixer._CALL.set(call_for(ctx))
    mixer._SETTINGS = call_for(ctx).services.settings
    return ctx
