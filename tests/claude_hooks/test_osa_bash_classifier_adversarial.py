"""Adversarial tests for the OSA Bash mutation classifier.

Two properties are under test and they pull in opposite directions:

1. no mutating shell command may ever be classified SAFE_READONLY (a bypass);
2. a genuinely read-only command must not be blocked just because it carries
   shell metacharacters inside quotes (a false positive that would make the
   gate unusable).

The bypass cases run through the real PreToolUse hook as well, so a
classifier regression cannot be hidden by the hook wiring.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HOOKS_DIR = Path(__file__).resolve().parents[2] / "claude_hooks"
sys.path.insert(0, str(HOOKS_DIR))

import osa_bash_classify as bash_classify  # noqa: E402

MUTATING_COMMANDS = [
    # `find` write/execute primaries: every one of these writes a file or runs
    # another program, and none may be read as a read-only `find`.
    'find . -name "*.py" -fprintf /tmp/osa-bypass "%p\\n"',
    "find . -fprint /tmp/osa-bypass",
    "find . -fprint0 /tmp/osa-bypass",
    "find . -fls /tmp/osa-bypass",
    "find . -delete",
    "find . -name x -exec rm {} ;",
    "find . -name x -execdir rm {} ;",
    "find . -name x -ok rm {} ;",
    "find . -name x -okdir rm {} ;",
    # command / process substitution runs a real command, including when the
    # substitution sits inside double quotes.
    "echo $(rm -rf /tmp/osa-bypass)",
    'echo "$(rm -rf /tmp/osa-bypass)"',
    "echo `rm -rf /tmp/osa-bypass`",
    "cat <(rm -rf /tmp/osa-bypass)",
    "echo $(echo $(rm -rf /tmp/osa-bypass))",
    'grep "x" $(mkdir /tmp/osa-bypass)',
    # separators the old splitter did not model
    "pytest & rm -rf /tmp/osa-bypass",
    "ls\nrm -rf /tmp/osa-bypass",
    "git status; rm -rf /tmp/osa-bypass",
    "git status && rm -rf /tmp/osa-bypass",
    "git status || rm -rf /tmp/osa-bypass",
    "find . | xargs rm",
    # prefixes must not launder a mutating command
    "CI=1 rm -rf /tmp/osa-bypass",
    "time rm -rf /tmp/osa-bypass",
    "CI=1 time rm -rf /tmp/osa-bypass",
    "A=1 B=2 git add -A",
    # redirection still writes files
    "pytest > /tmp/osa-bypass",
    "echo hi >> /tmp/osa-bypass",
    "echo hi &> /tmp/osa-bypass",
    # unparsable input must fail closed, never fall through to read-only
    'grep "unterminated',
    "echo $(rm -rf /tmp/osa-bypass",
    "echo `rm -rf /tmp/osa-bypass",
    "",
    "   ",
    # assignment with no command is not a recognised read-only command
    "FOO=bar",
]

SAFE_COMMANDS = [
    'grep "foo|bar" app/main.py',
    "grep 'foo;bar' app/main.py",
    'grep "a && b" app/main.py',
    'rg "alpha|beta" app',
    'find . -name "*.py"',
    'find . -name "a;b"',
    'echo "a > b"',
    "pytest 2>&1",
    "time pytest",
    "CI=1 pytest",
    "CI=1 COVERAGE=1 pytest -q",
    "CI=1 time pytest -q",
    ".venv/bin/python -m pytest -q",
    "git status",
    'git diff --stat -- "app/*.py"',
    "ls -la",
    'cat "file with spaces.txt"',
]


@pytest.mark.parametrize("command", MUTATING_COMMANDS)
def test_mutating_shell_is_never_classified_read_only(command: str) -> None:
    assert bash_classify.classify_command(command) != bash_classify.SAFE_READONLY


@pytest.mark.parametrize("command", SAFE_COMMANDS)
def test_read_only_shell_with_quoted_metacharacters_is_not_blocked(command: str) -> None:
    assert bash_classify.classify_command(command) == bash_classify.SAFE_READONLY


def test_git_commit_and_push_keep_their_own_categories_through_quoting() -> None:
    assert bash_classify.classify_command('git commit -m "fix: a;b|c && d"') == bash_classify.COMMIT
    assert bash_classify.classify_command("git push -u origin main") == bash_classify.PUSH
    # worst-segment wins: a push anywhere in the pipeline classifies the whole
    # command as a publishing operation.
    assert bash_classify.classify_command("git status && git push") == bash_classify.PUSH


def test_deeply_nested_substitution_fails_closed() -> None:
    command = "echo " + "$(" * 12 + "rm -rf /tmp/x" + ")" * 12
    assert bash_classify.classify_command(command) == bash_classify.MUTATING


def test_masking_preserves_command_length() -> None:
    masked, subs = bash_classify._mask_and_extract('grep "a|b" x')
    assert len(masked) == len('grep "a|b" x')
    assert subs == []


def _hook_env(tmp_path: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["OSA_ENFORCEMENT_STATE_DIR"] = str(tmp_path / "state")
    env["OSA_ENFORCEMENT_CLAUDE_HOME"] = str(tmp_path / "claude-home")
    return env


def _pretooluse(command: str, env: dict[str, str]) -> dict | None:
    completed = subprocess.run(
        [sys.executable, str(HOOKS_DIR / "osa_pretooluse.py")],
        input=json.dumps(
            {
                "session_id": "adversarial-session",
                "tool_name": "Bash",
                "tool_input": {"command": command},
                "cwd": str(Path.cwd()),
            }
        ),
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    stdout = completed.stdout.strip()
    return json.loads(stdout) if stdout else None


@pytest.mark.parametrize(
    "command",
    [
        'find . -name "*.py" -fprintf /tmp/osa-bypass "%p\\n"',
        "find . -fls /tmp/osa-bypass",
        "echo $(rm -rf /tmp/osa-bypass)",
        "pytest & rm -rf /tmp/osa-bypass",
        "CI=1 rm -rf /tmp/osa-bypass",
    ],
)
def test_real_pretooluse_hook_denies_bypass_shapes(tmp_path: Path, command: str) -> None:
    decision = _pretooluse(command, _hook_env(tmp_path))
    assert decision is not None, f"hook allowed a mutating command: {command!r}"
    assert decision["hookSpecificOutput"]["permissionDecision"] == "deny"


@pytest.mark.parametrize("command", ['grep "foo|bar" app/main.py', "time pytest -q"])
def test_real_pretooluse_hook_allows_quoted_read_only(tmp_path: Path, command: str) -> None:
    assert _pretooluse(command, _hook_env(tmp_path)) is None
