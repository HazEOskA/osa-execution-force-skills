"""Conservative, fail-closed classification of Bash commands for the OSA
PreToolUse mutation gate.

This is not a full shell implementation, but it does model the parts of shell
syntax that decide *which programs actually run*: quoting, escaping, top-level
control/pipe operators, and command/process substitution. It only needs one
safety property: a command that could plausibly mutate the filesystem, git
state, or installed dependencies must never be classified SAFE_READONLY.
Anything not confidently recognised as read-only falls through to MUTATING.

Quoting is modelled so that read-only commands carrying shell metacharacters
inside quotes (``grep "foo|bar"``) are not falsely gated, while substitutions
(``echo $(rm -rf x)``) are still classified by the worst command they run.
"""

from __future__ import annotations

import re

SAFE_READONLY = "SAFE_READONLY"
COMMIT = "COMMIT"
PUSH = "PUSH"
MUTATING = "MUTATING"

# Placeholder written over every character that lives inside quotes or inside
# an already-extracted substitution. Same length as the original text, so the
# masked string stays positionally aligned with the command it came from.
_MASK_CHAR = "Q"

# Top-level shell separators. A single `&` is a separator too (`pytest & rm -rf
# x` runs both), but `2>&1` and `&>file` are redirections, not separators, so
# the `&` alternative excludes those two shapes.
_SEGMENT_SPLIT_PATTERN = re.compile(r"&&|\|\||;|\||\n|\r|(?<![<>])&(?![>&])")

_MAX_SUBSTITUTION_DEPTH = 8

_PUSH_PATTERNS = (re.compile(r"^git\s+push\b"),)
_COMMIT_PATTERNS = (re.compile(r"^git\s+commit\b"),)

# `find` primaries that execute another program or write a file. `-exec` also
# covers `-execdir`, `-ok` covers `-okdir`, and `-fprint` covers `-fprintf`
# and `-fprint0` -- all of which write to a path rather than to stdout.
_FIND_WRITE_PRIMARIES = r"(?:delete|exec\w*|ok\w*|fprint\w*|fls)"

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
    re.compile(r"^xargs\b"),
    re.compile(r"^find\b.*(?<!\S)-" + _FIND_WRITE_PRIMARIES + r"(?!\w)"),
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
    re.compile(r"^find\b"),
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

# Prefixes that modify how the following command runs without being a command
# themselves. Stripping them lets `time pytest` and `CI=1 pytest` be judged by
# `pytest`, instead of falling into the unrecognised-therefore-MUTATING bucket.
_ENV_ASSIGNMENT_PREFIX = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=\S*\s+")
_RUNNER_PREFIX = re.compile(r"^time\s+")
_MAX_PREFIX_STRIPS = 16


class UnparsableCommandError(ValueError):
    """The command cannot be scanned (unterminated quote or substitution)."""


def _mask_and_extract(command: str, depth: int = 0) -> tuple[str, list[str]]:
    """Return (masked_command, substitution_sources).

    Every character inside quotes is replaced by ``_MASK_CHAR`` so that shell
    operators and redirections are only ever detected where the shell would
    really honour them. Command substitutions (``$(...)``, backticks) and
    process substitutions (``<(...)``, ``>(...)``) are masked out of the
    parent command and returned separately, because their contents run as
    real commands -- including inside double quotes.
    """
    if depth > _MAX_SUBSTITUTION_DEPTH:
        raise UnparsableCommandError("substitution nesting too deep")
    masked: list[str] = []
    substitutions: list[str] = []
    index = 0
    length = len(command)
    quote: str | None = None
    while index < length:
        char = command[index]
        if char == "\\" and quote != "'" and index + 1 < length:
            masked.append(_MASK_CHAR)
            masked.append(_MASK_CHAR)
            index += 2
            continue
        if quote is None and char in ("'", '"'):
            quote = char
            masked.append(char)
            index += 1
            continue
        if quote is not None and char == quote:
            quote = None
            masked.append(char)
            index += 1
            continue
        if quote != "'":
            opener = _substitution_opener(command, index, quote)
            if opener is not None:
                open_len, closer = opener
                end = _find_closer(command, index + open_len, closer)
                inner = command[index + open_len : end]
                inner_masked, inner_subs = _mask_and_extract(inner, depth + 1)
                substitutions.append(inner_masked)
                substitutions.extend(inner_subs)
                masked.append(_MASK_CHAR * (end + 1 - index))
                index = end + 1
                continue
        masked.append(char if quote is None else _MASK_CHAR)
        index += 1
    if quote is not None:
        raise UnparsableCommandError("unterminated quote")
    return "".join(masked), substitutions


def _substitution_opener(command: str, index: int, quote: str | None) -> tuple[int, str] | None:
    """Length of the opening token and the closing character, if a
    substitution starts at ``index``."""
    if command.startswith("$(", index):
        return 2, ")"
    if command[index] == "`":
        return 1, "`"
    if quote is None and command.startswith(("<(", ">("), index):
        return 2, ")"
    return None


def _find_closer(command: str, start: int, closer: str) -> int:
    """Index of the closing character for a substitution opened before
    ``start``, honouring nesting, quoting, and backslash escapes."""
    depth = 0
    index = start
    length = len(command)
    quote: str | None = None
    while index < length:
        char = command[index]
        if char == "\\" and quote != "'" and index + 1 < length:
            index += 2
            continue
        if quote is not None:
            if char == quote:
                quote = None
            index += 1
            continue
        if char in ("'", '"'):
            quote = char
            index += 1
            continue
        if closer == ")":
            if command.startswith("$(", index):
                depth += 1
                index += 2
                continue
            if char == "(":
                depth += 1
                index += 1
                continue
            if char == ")":
                if depth == 0:
                    return index
                depth -= 1
                index += 1
                continue
        elif char == closer:
            return index
        index += 1
    raise UnparsableCommandError("unterminated substitution")


def _strip_prefixes(segment: str) -> str:
    """Drop `time` and `VAR=value` prefixes so the real command is classified."""
    for _ in range(_MAX_PREFIX_STRIPS):
        stripped = _ENV_ASSIGNMENT_PREFIX.sub("", segment, count=1)
        stripped = _RUNNER_PREFIX.sub("", stripped, count=1)
        if stripped == segment:
            return segment
        segment = stripped.lstrip()
    return segment


def _split_segments(command: str) -> list[str]:
    masked, substitutions = _mask_and_extract(command)
    segments: list[str] = []
    for source in [masked, *substitutions]:
        segments.extend(
            segment.strip() for segment in _SEGMENT_SPLIT_PATTERN.split(source) if segment.strip()
        )
    return segments


def classify_segment(segment: str) -> str:
    segment = _strip_prefixes(segment.strip())
    if not segment:
        return MUTATING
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
    """Classify a full Bash command string. Empty/whitespace-only input, and
    input this scanner cannot parse, are treated as MUTATING (fail closed)
    rather than silently allowed."""
    try:
        segments = _split_segments(command)
    except UnparsableCommandError:
        return MUTATING
    if not segments:
        return MUTATING
    worst = SAFE_READONLY
    for segment in segments:
        category = classify_segment(segment)
        if _PRIORITY[category] > _PRIORITY[worst]:
            worst = category
    return worst
