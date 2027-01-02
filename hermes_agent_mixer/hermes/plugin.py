"""Hermes plugin declarations for Agent Mixer.

Declares the ``/mixer`` slash command and the ``pre_tool_call``, ``pre_llm_call``,
``subagent_start``, ``subagent_stop`` and ``post_tool_call`` hooks with the Hermes Python plugin
SDK. Session identity follows D1 and D2:

* hooks use the session id of the event Hermes passes; they never read env or ContextVars for it;
* the command takes the session id Hermes passes it; with none it falls back to the chat key,
  mapped to a session through ``pre_llm_call``; with neither it refuses;
* subagents link to their parent and share its dials and per-turn budget.

``post_tool_call`` only notes the directory a terminal command ended in, so a relative file path
resolves where the file tools will write it.
"""

from __future__ import annotations

import contextlib
import json
import logging
import time
from collections.abc import Iterator
from contextvars import ContextVar
from pathlib import Path
from threading import RLock
from typing import Any

from hermes_sdk import CommandContext, HookContext, Plugin, SetupContext, subagent, tool, turn
from hermes_sdk.hooks import AddContext, RequestApproval, ToolBlock

from ..core import board, settings
from ..core.mixer import Mixer
from ..core.store import StoreLockTimeout
from . import storage, tools
from .ports import HermesPorts

log = logging.getLogger("agent_mixer")

features = Plugin()

#: The SDK context of the Hermes call being served; None outside one.
_CALL: ContextVar[Any] = ContextVar("agent_mixer_call", default=None)

KEY_IDLE_SECONDS = 24 * 3600.0
MAX_KEYS = 1000

_MIXER: Mixer | None = None
_SETTINGS: Any = None  # the profile's settings service, kept from the last call served
_LIVE_CWD: dict[str, str] = {}  # task id -> the directory its last terminal command ended in
_KEY_SID: dict[str, tuple[str, float]] = {}  # chat key -> (session id, last seen)
_PENDING: dict[str, list[tuple[str, Any]]] = {}  # chat key -> changes waiting for its next turn
_LOCK = RLock()


def _now() -> float:
    return time.time()


@contextlib.contextmanager
def _serving(call: Any) -> Iterator[None]:
    """Use this call's services and session for everything inside."""
    global _SETTINGS
    _SETTINGS = call.services.settings
    token = _CALL.set(call)
    try:
        yield
    finally:
        _CALL.reset(token)


def _session_value(name: str) -> str:
    try:
        return str(getattr(_CALL.get().session, name) or "").strip()
    except Exception:  # noqa: BLE001 - no session behind this call
        return ""


def _saved() -> dict:
    if _SETTINGS is None:
        return {}
    found = {}
    for key in settings.SAVED_KEYS:
        try:
            value = _SETTINGS.get(key, None)
        except Exception:  # noqa: BLE001 - a broken config read must not break enforcement
            value = None
        if value is not None:
            found[key] = value
    return found


def get_mixer() -> Mixer:
    """The process-wide Mixer (created lazily so tests can drive it)."""
    global _MIXER
    call = _CALL.get()
    if call is None:
        raise RuntimeError("Hermes home is unavailable; refusing to use a separate panel store")
    store = storage.state_store(Path(call.services.data_dir))
    if _MIXER is None or getattr(_MIXER.store, "root", None) != store.root:
        _MIXER = Mixer(store, _saved, clock=lambda: _now())
    return _MIXER


def reset_mixer() -> None:
    """Drop all process state (test/reset seam)."""
    global _MIXER, _SETTINGS
    _MIXER = None
    _SETTINGS = None
    with _LOCK:
        _KEY_SID.clear()
        _PENDING.clear()
        _LIVE_CWD.clear()


def _extra_globs() -> list[str]:
    if _SETTINGS is None:
        return []
    value, ok = settings.coerce("extra_write_tools", _SETTINGS.get("extra_write_tools", None) or [])
    return value if ok else []


def _ports(task_id: str) -> HermesPorts:
    with _LOCK:
        live = _LIVE_CWD.get(task_id)
    return HermesPorts(workspace=_session_value("cwd") or None, live_cwd=live)


def _note_terminal_cwd(task_id: str, result: Any) -> None:
    """Remember the directory a terminal command reported it ended in."""
    try:
        data = json.loads(result) if isinstance(result, str) else result
        cwd = data.get("cwd")
    except (ValueError, AttributeError):
        return
    if task_id and isinstance(cwd, str) and cwd:
        with _LOCK:
            if len(_LIVE_CWD) >= MAX_KEYS:
                _LIVE_CWD.clear()
            _LIVE_CWD[task_id] = cwd


def _session(session_id: str, task_id: str) -> str:
    return (session_id or "").strip() or (task_id or "").strip()


# -- hooks ------------------------------------------------------------------------------------------


def _pre_tool_call(tool_name: str = "", args: dict | None = None, task_id: str = "",
                   session_id: str = "", **kwargs: Any) -> dict[str, Any] | None:
    """Ordered decision for one tool call. None = no opinion."""
    call = tools.to_call(tool_name, args, _extra_globs())
    if call is None:
        return None
    try:
        decision = get_mixer().decide(
            _session(session_id, task_id), call, _ports(task_id), task_id=task_id or None)
    except (RuntimeError, OSError, StoreLockTimeout):
        log.exception("agent-mixer: shared Hermes state is unavailable")
        return {"action": "block", "reason": "Agent Mixer state is unavailable; tool call refused."}
    return tools.to_directive(decision)


def _pre_llm_call(session_id: str = "", task_id: str = "", turn_id: str = "", parent_session_id: str = "",
                  **kwargs: Any) -> dict[str, str] | None:
    """Turn boundary: reset this turn's budget, learn the chat key, apply parked changes, state the rules."""
    mixer = get_mixer()
    sid = _session(session_id, task_id)
    if not sid:
        return None
    parent = (parent_session_id or "").strip()
    child = bool(parent) or mixer.parent_of(sid) is not None
    mixer.begin_turn(sid, None, parent=parent or None)  # every pre_llm_call is a new turn
    if not child:
        key = _session_value("key")
        if key:
            with _LOCK:
                _KEY_SID[key] = (sid, _now())
                waiting = _PENDING.pop(key, [])
                _prune_keys()
            for knob, value in waiting:
                try:
                    mixer.set_session(sid, knob, value)
                except (KeyError, ValueError):
                    log.warning("agent-mixer: dropped parked change %s=%r", knob, value)
    text = mixer.rules_line(sid)
    return {"context": text} if text else None


def _prune_keys() -> None:
    now = _now()
    for key in [k for k, (_s, seen) in _KEY_SID.items() if now - seen > KEY_IDLE_SECONDS]:
        _KEY_SID.pop(key, None)
    for key in sorted(_KEY_SID, key=lambda k: _KEY_SID[k][1])[: max(len(_KEY_SID) - MAX_KEYS, 0)]:
        _KEY_SID.pop(key, None)
    for key in [k for k in _PENDING if k not in _KEY_SID and len(_PENDING) > MAX_KEYS]:
        _PENDING.pop(key, None)


def _subagent_start(parent_session_id: str = "", child_session_id: str = "", **kwargs: Any) -> None:
    get_mixer().link_child(child_session_id or "", parent_session_id or "")


def _subagent_stop(child_session_id: str = "", **kwargs: Any) -> None:
    get_mixer().drop(child_session_id or "")


# -- the /mixer command -----------------------------------------------------------------------------


def _identify() -> tuple[str, str]:
    """('session', id) | ('key', chat key not yet mapped) | ('none', '')  (D1)."""
    call = _CALL.get()
    sid = str(getattr(call, "session_id", "") or "").strip()
    if sid:
        return "session", sid
    key = str(getattr(call, "session_key", "") or "").strip()
    if key:
        with _LOCK:
            mapped = _KEY_SID.get(key)
        return ("session", mapped[0]) if mapped else ("key", key)
    return "none", ""


class _HermesTarget(board.Target):
    def __init__(self, kind: str, ident: str) -> None:
        self.kind, self.ident = kind, ident
        self.name = ident if kind == "session" else ("" if kind == "none" else f"chat {ident}")

    def _parked(self) -> dict:
        with _LOCK:
            return dict(_PENDING.get(self.ident, []))

    def effective(self) -> settings.Effective:
        mixer = get_mixer()
        if self.kind == "session":
            return mixer.effective(self.ident)
        if self.kind == "key":
            return settings.resolve(_saved(), self._parked(), session=self.name)
        return settings.resolve(_saved(), None, session="")

    def _refuse(self) -> board.Refusal:
        return board.Refusal(
            "mixer: can't tell which chat or session this is (nothing is bound here), so nothing was "
            "changed. Set a saved default with `/mixer save <dial> <value>` (for example "
            "`/mixer save edits plan`) or in the plugin settings.")

    def set(self, knob: str, value: Any) -> str:
        if self.kind == "session":
            get_mixer().set_session(self.ident, knob, value)
            return f" (this session only: {self.ident})"
        if self.kind == "key":
            with _LOCK:
                waiting = [(k, v) for k, v in _PENDING.get(self.ident, []) if k != knob]
                waiting.append((knob, value))
                _PENDING[self.ident] = waiting
            return f" (this chat only: {self.ident}; applies from its next turn)"
        raise self._refuse()

    def reset(self) -> str:
        if self.kind == "session":
            get_mixer().reset_session(self.ident)
            return "mixer: reset to the saved defaults for this session."
        if self.kind == "key":
            with _LOCK:
                _PENDING.pop(self.ident, None)
            return "mixer: dropped the changes waiting for this chat's next turn."
        raise self._refuse()

    def _writer(self):
        if _SETTINGS is None:
            raise board.Refusal("mixer: save is not available here (config writer missing).")
        return _SETTINGS.set

    def save_current(self) -> str:
        if self.kind == "none":
            raise self._refuse()
        write = self._writer()
        eff = self.effective()
        for knob in settings.DIALS:
            write(knob, eff.values[knob])
        return "mixer: saved these as the plugin defaults (all new sessions start here)."

    def save_one(self, knob: str, value: Any) -> str:
        self._writer()(knob, value)
        shown = ", ".join(value) if isinstance(value, list) else value
        return f"mixer: saved {knob} = {shown or '(none)'} as the plugin default (all new sessions start here)."

    def saved_list(self, knob: str) -> list[str]:
        return list(settings.coerce(knob, _saved().get(knob) or [])[0])


def _mixer_command(raw_args: str = "") -> str | None:
    """/mixer board and subcommands; saved defaults go through the host-owned config writer."""
    kind, ident = _identify()
    return board.handle_command(raw_args, _HermesTarget(kind, ident))


# -- declarations -----------------------------------------------------------------------------------


@features.on(tool.before_call)
def _before_call(ctx: HookContext, event) -> ToolBlock | RequestApproval | None:
    with _serving(ctx):
        directive = _pre_tool_call(
            tool_name=event.tool_name, args=dict(event.args or {}),
            task_id=str(event.task_id or ""), session_id=str(event.session_id or ""))
    if directive is None:
        return None
    if directive["action"] == "approve":
        return RequestApproval(directive["message"], directive.get("rule_key"))
    return ToolBlock(directive.get("message") or directive["reason"])


@features.on(tool.finished)
def _after_call(ctx: HookContext, event) -> None:
    if event.tool_name == "terminal":
        _note_terminal_cwd(str(event.task_id or ""), event.result)


@features.on(turn.before_start)
def _before_turn(ctx: HookContext, event) -> AddContext | None:
    with _serving(ctx):
        added = _pre_llm_call(
            session_id=str(event.session_id or ""), task_id=str(event.task_id or ""),
            turn_id=str(event.turn_id or ""), parent_session_id=str(event.parent_session_id or ""))
    return AddContext(added["context"]) if added else None


@features.on(subagent.started)
def _child_started(ctx: HookContext, event) -> None:
    with _serving(ctx):
        _subagent_start(
            parent_session_id=str(event.parent_session_id or ""),
            child_session_id=str(event.child_session_id or ""))


@features.on(subagent.stopped)
def _child_stopped(ctx: HookContext, event) -> None:
    with _serving(ctx):
        _subagent_stop(child_session_id=str(event.child_session_id or ""))


@features.command(
    "mixer",
    "Show or change the Agent Mixer dials (edits, scope, lines, deps)",
    args_hint="[edits ask|auto|plan] [scope add|remove|clear <glob>] [lines N|off] [deps allow|ask|block] "
              "[save [<dial> <value>]] [reset]",
)
def _slash(ctx: CommandContext, raw_args: str) -> str | None:
    with _serving(ctx):
        return _mixer_command(raw_args)


def _on_unload() -> None:
    """Clear module state so a reload starts fresh."""
    mixer = _MIXER
    if mixer is not None:
        mixer.on_unload()
    reset_mixer()


def _setup(ctx: SetupContext):
    return _on_unload


def declare(target: Plugin) -> Plugin:
    """Declare Mixer on *target*. Setup goes on the exported plugin: an included group cannot carry it."""
    target.include(features)
    target.setup(_setup)
    return target


plugin = declare(Plugin())
