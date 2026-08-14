"""Conservative, fail-closed classification of Bash commands for the OSA
PreToolUse mutation gate.

This does not attempt to be a real shell parser (arbitrary quoting, command
substitution, and control flow are not fully modelled). It only needs one
safety property: a command that could plausibly mutate the filesystem, git
state, or installed dependencies must never be classified SAFE_READONLY.
Anything not confidently recognised as read-only falls through to MUTATING.
"""

from __future__ import annotations

import re

SAFE_READONLY = "SAFE_READONLY"
COMMIT = "COMMIT"
PUSH = "PUSH"
MUTATING = "MUTATING"

# A command is split on top-level shell control/pipe operators so that
# `git status && rm -rf /` is judged by its worst segment, not its first.
_SEGMENT_SPLIT_PATTERN = re.compile(r"&&|\|\||;|\|")

_PUSH_PATTERNS = (re.compile(r"^git\s+push\b"),)
_COMMIT_PATTERNS = (re.compile(r"^git\s+commit\b"),)

_MUTATING_PATTERNS = (
    re.compile(r"^git\s+add\b"),
    re.compile(r"^git\s+merge\b"),
    re.compile(r"^git\s+rebase\b"),
    re.compile(r"^git\s+reset\b"),
    re.compile(r"^git\s+clean\b"),
    re.compile(r"^git\s+checkout\b"),
    re.compile(r"^git\s+switch\b"),
    re.compile(r"^git\s+apply\b"),
    re.compile(r"^git\s+stash\b"),
    re.compile(r"^git\s+tag\b"),
    re.compile(r"^rm\b"),
    re.compile(r"^mv\b"),
    re.compile(r"^cp\b"),
    re.compile(r"^mkdir\b"),
    re.compile(r"^rmdir\b"),
    re.compile(r"^touch\b"),
    re.compile(r"^chmod\b"),
    re.compile(r"^chown\b"),
    re.compile(r"^ln\b"),
    re.compile(r"^sed\b.*-i\b"),
    re.compile(r"^tee\b"),
    re.compile(r"^dd\b"),
    re.compile(r"^truncate\b"),
    re.compile(r"[^0-9]>>?[^=]"),  # shell redirection writing to a file
    re.compile(r"^pip3?\s+(install|uninstall)\b"),
    re.compile(r"^(npm|pnpm|yarn)\s+(install|ci|add|uninstall|remove|update|upgrade)\b"),
    re.compile(r"^poetry\s+(add|remove|install|update)\b"),
    re.compile(r"^cargo\s+(install|add|update)\b"),
    re.compile(r"^go\s+(install|get)\b"),
    re.compile(r"^alembic\s+(upgrade|downgrade)\b"),
    re.compile(r"manage\.py\s+migrate\b"),
    re.compile(r"^curl\b.*-X\s*(POST|PUT|DELETE|PATCH)", re.IGNORECASE),
    re.compile(r"^wget\b.*-O\b"),
    re.compile(r"^docker\s+(rm|rmi|build|push|run)\b"),
    re.compile(r"^kubectl\s+(apply|delete|create)\b"),
)

# Test/lint/typecheck invocations are deliberately treated as read-only:
# they may write gitignored caches (.pytest_cache/, .coverage, htmlcov/,
# __pycache__/) but never mutate tracked source, so requiring an open OSA
# host action just to run the project's own test suite would make this
# enforcement unusable rather than safe. Note this only covers *running*
# them -- `pip install` above is still gated separately.
_TOOLCHAIN_PREFIX = r"^(\.venv/bin/|venv/bin/)?"

_SAFE_READONLY_PATTERNS = (
    re.compile(r"^git\s+status\b"),
    re.compile(r"^git\s+diff\b"),
    re.compile(r"^git\s+log\b"),
    re.compile(r"^git\s+show\b"),
    re.compile(r"^git\s+branch\b"),
    re.compile(r"^git\s+rev-parse\b"),
    re.compile(r"^git\s+remote\s+(-v|show)\b"),
    re.compile(r"^git\s+blame\b"),
    re.compile(r"^git\s+ls-files\b"),
    re.compile(r"^git\s+describe\b"),
    re.compile(r"^pwd\b"),
    re.compile(r"^ls\b"),
    re.compile(r"^cat\b"),
    re.compile(r"^head\b"),
    re.compile(r"^tail\b"),
    re.compile(r"^find\b(?!.*-delete)(?!.*-exec)"),
    re.compile(r"^grep\b"),
    re.compile(r"^rg\b"),
    re.compile(r"^echo\b"),
    re.compile(r"^printenv\b"),
    re.compile(r"^env\b$"),
    re.compile(r"^whoami\b"),
    re.compile(r"^which\b"),
    re.compile(r"^wc\b"),
    re.compile(r"^file\b"),
    re.compile(r"^stat\b"),
    re.compile(r"^diff\b"),
    re.compile(r"^python3?\s+(-{1,2}version|--help)\b"),
    re.compile(r"^tree\b"),
    re.compile(r"^du\b"),
    re.compile(r"^df\b"),
    re.compile(_TOOLCHAIN_PREFIX + r"pytest\b"),
    re.compile(_TOOLCHAIN_PREFIX + r"python3?\s+-m\s+pytest\b"),
    re.compile(_TOOLCHAIN_PREFIX + r"ruff\b"),
    re.compile(_TOOLCHAIN_PREFIX + r"python3?\s+-m\s+ruff\b"),
    re.compile(_TOOLCHAIN_PREFIX + r"mypy\b"),
    re.compile(_TOOLCHAIN_PREFIX + r"python3?\s+-m\s+mypy\b"),
    re.compile(_TOOLCHAIN_PREFIX + r"python3?\s+-m\s+compileall\b"),
    re.compile(r"^npm\s+(test|run\s+(test|lint|typecheck))\b"),
    re.compile(r"^(yarn|pnpm)\s+(test|lint|typecheck)\b"),
)


def _split_segments(command: str) -> list[str]:
    return [segment.strip() for segment in _SEGMENT_SPLIT_PATTERN.split(command) if segment.strip()]


def classify_segment(segment: str) -> str:
    if any(pattern.search(segment) for pattern in _PUSH_PATTERNS):
        return PUSH
    if any(pattern.search(segment) for pattern in _COMMIT_PATTERNS):
        return COMMIT
    if any(pattern.search(segment) for pattern in _MUTATING_PATTERNS):
        return MUTATING
    if any(pattern.match(segment) for pattern in _SAFE_READONLY_PATTERNS):
        return SAFE_READONLY
    return MUTATING


_PRIORITY = {PUSH: 3, COMMIT: 2, MUTATING: 1, SAFE_READONLY: 0}


def classify_command(command: str) -> str:
    """Classify a full Bash command string. Empty/whitespace-only input is
    treated as MUTATING (fail closed) rather than silently allowed."""
    segments = _split_segments(command)
    if not segments:
        return MUTATING
    worst = SAFE_READONLY
    for segment in segments:
        category = classify_segment(segment)
        if _PRIORITY[category] > _PRIORITY[worst]:
            worst = category
    return worst
