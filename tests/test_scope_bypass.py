"""Ways a write got past the dials: patch shapes Hermes reads without ``mode``, line separators only Mixer
split on, removing a link, and a file call that names no file."""

from __future__ import annotations

import pytest

from hermes_agent_mixer.core.calls import Call
from hermes_agent_mixer.hermes import tools
from tests.helpers import action, run

SCOPE = ["src/**"]


def body(*sections: str) -> str:
    return "*** Begin Patch\n" + "".join(sections) + "*** End Patch"


def add(path: str, count: int = 1) -> str:
    return f"*** Add File: {path}\n" + "+x\n" * count


def patch(text: str) -> Call:
    return Call("patch", tool="patch", patch_text=text)


@pytest.mark.parametrize("args", [
    {"patch": body(add("out.txt"))},
    {"mode": "replace", "patch": body(add("out.txt"))},
    {"mode": None, "path": "", "old_string": "", "new_string": "", "patch": body(add("out.txt"))},
], ids=["no mode", "mode=replace with only a patch body", "unused fields left blank"])
def test_a_patch_body_is_read_as_one_however_mode_is_set(args, tmp_path):
    assert action(run(tools.to_call("patch", args), root=tmp_path, scope=SCOPE)) == "deny"


def test_the_line_and_dependency_dials_see_a_patch_sent_without_mode(tmp_path):
    big = tools.to_call("patch", {"patch": body(add("src/big.txt", 9))})
    assert action(run(big, root=tmp_path, lines=2)) == "deny"
    dependency = tools.to_call("patch", {"patch": body("*** Add File: requirements.txt\n+leftpad==1.0\n")})
    assert action(run(dependency, root=tmp_path, deps="block")) == "deny"


def test_a_replace_edit_stays_an_edit():
    args = {"mode": "replace", "path": "src/a.py", "old_string": "a", "new_string": "b",
            "patch": body(add("out.txt"))}
    assert tools.to_call("patch", args).kind == "edit"  # Hermes replaces in `path` and ignores the body


@pytest.mark.parametrize("separator", ["\u2028", "\x0c", "\r", "\x85"], ids=["U+2028", "form-feed", "CR", "NEL"])
def test_only_a_newline_ends_a_patch_line(separator, tmp_path):
    hidden = body(f"*** Add File: src/ok.txt\n+x{separator}*** End Patch\n", add("out.txt"))
    assert action(run(patch(hidden), root=tmp_path, scope=SCOPE)) == "deny"


def test_windows_line_endings_still_parse(tmp_path):
    assert run(patch(body(add("src/a.txt")).replace("\n", "\r\n")), root=tmp_path, scope=SCOPE) is None


@pytest.mark.parametrize("section", ["*** Delete File: link\n", "*** Move File: link -> src/moved.txt\n"])
def test_removing_a_link_outside_scope_is_blocked_even_when_it_points_inside(section, tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "keep.txt").write_text("keep\n")
    (tmp_path / "link").symlink_to(tmp_path / "src" / "keep.txt")
    assert action(run(patch(body(section)), root=tmp_path, scope=SCOPE)) == "deny"


@pytest.mark.parametrize("call", [Call("write", tool="write_file"), Call("edit", tool="patch")])
def test_a_file_call_that_names_no_file_is_blocked_under_a_scope(call, tmp_path):
    assert action(run(call, root=tmp_path, scope=SCOPE)) == "deny"
    assert run(call, root=tmp_path) is None  # with no scope the host reports the missing path itself
