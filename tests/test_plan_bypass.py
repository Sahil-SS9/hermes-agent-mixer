"""Commands plan mode called read-only although bash ran something or wrote a file. Each one was run for real
before it was listed here."""

from __future__ import annotations

import pytest

from hermes_agent_mixer.core import shell

RUNS_OR_WRITES = [
    # programs' own flags
    "git grep -O'touch m' a",
    "git grep -nO'touch m' a",
    "git grep --open-files='touch m' a",
    "sort --outp=m a.txt",
    "file -Cm a.txt",
    "tree -R -H . -L 1",
    "printf -v 'x[$(touch m)]' a",
    "printf '%n' 'x[$(touch m)]'",
    # comments and quoting the reader did not follow
    "ls #'\ntouch m\n#'",
    'git log -1 #"\ntouch m\n#"',
    "echo $'\\'' ; touch m #'",
    "git diff $'\\x2d\\x2doutput=m' HEAD~1",
    'git diff $"--output=m" HEAD~1',
    # words the shell builds after they were checked
    "git diff {--output=m,HEAD~1}",
    "git diff {--output=m,{}}",
    "sort -{o,} m a.txt",
    "echo --output=m; git diff $_ HEAD~1",
    'echo --output=m; git diff "$_" HEAD~1',
    "git diff 'x --output=m y' $BASH_COMMAND",
    "echo ' --output=m '; git diff HEAD~1 $BASH_EXECUTION_STRING",
    "git diff ${BASH_COMMAND}",
    "echo ${x:='$(touch m)'}; echo ${x@P}",
    "echo 'a[$(touch m)]'; echo $[_]",
    "echo 'a[$(touch m)]'; echo ${HOME:_}",
]

STILL_READ_ONLY = [
    "git diff --text HEAD~1",
    "git diff --no-ext-diff --no-textconv HEAD~1",
    "git log -SOk -1",
    "git grep -n a",
    "git show HEAD@{0}",
    "find . -name '*.{a,b}'",
    'echo "$HOME" # it\'s fine',
    "ls ${HOME} $PWD",
    'printf \'%s\\n\' "$USER"',
    "sort -k1 -u a.txt",
    "cat a.txt # then rm it ; rm a.txt",
]


@pytest.mark.parametrize("command", RUNS_OR_WRITES)
def test_plan_mode_refuses_what_would_run_or_write(command):
    assert shell.classify_plan(command, "posix")[0] is False


@pytest.mark.parametrize("command", STILL_READ_ONLY)
def test_plan_mode_still_allows_ordinary_reads(command):
    assert shell.classify_plan(command, "posix")[0] is True
