"""Classification of non-local (MCP) tool calls for the OSA PreToolUse gate.

Local filesystem/Bash mutation is not the only way a Claude Code session can
change a repository's remote state -- GitHub's MCP tools can create/update/
delete files, push commits, and merge PRs directly through the GitHub API,
never touching the local working tree at all. This module extends the same
deny-by-default philosophy to that surface: an explicit allowlist of
read-only GitHub operations is always allowed; every other recognised
GitHub tool call requires an open OSA host action (and, for file-path
operations, action scope); a smaller, stricter set of "finalize" operations
(merge, branch update, workflow trigger) requires OSA to have already
verified the result, exactly like git push locally.

For any *other* MCP server this doesn't specifically recognise, a
conservative name-based heuristic applies: a tool whose name reads like a
write/mutate verb (create/update/delete/push/commit/merge/deploy/...) and
isn't also a read/list/search/get/fetch verb requires an open host action
too. This is a best-effort net, not an exhaustive one -- a brand new,
oddly-named mutation surface can still slip through unrecognised; see the
module-level risk noted in the installer/tests for this.
"""

from __future__ import annotations

import re

ALLOW = "ALLOW"
SCOPED_MUTATING = "SCOPED_MUTATING"
FINALIZE_MUTATING = "FINALIZE_MUTATING"

_GITHUB_PREFIX_PATTERN = re.compile(r"^mcp__github__(.+)$")

_GITHUB_READ_ONLY = frozenset(
    {
        "get_file_contents",
        "get_me",
        "get_commit",
        "list_branches",
        "list_commits",
        "list_issues",
        "list_pull_requests",
        "list_releases",
        "list_repository_collaborators",
        "list_tags",
        "list_issue_fields",
        "list_issue_types",
        "search_code",
        "search_commits",
        "search_issues",
        "search_pull_requests",
        "search_repositories",
        "search_users",
        "get_label",
        "get_latest_release",
        "get_release_by_tag",
        "get_tag",
        "get_team_members",
        "get_teams",
        "issue_read",
        "pull_request_read",
        "actions_get",
        "actions_list",
        "get_check_run",
        "get_job_logs",
    }
)

# "Finalize"-tier: analogous to local `git push` -- these publish/complete
# something and require OSA to have already verified the submitted host
# action (mission_state == COMPLETED), not merely an open action.
_GITHUB_FINALIZE = frozenset(
    {
        "merge_pull_request",
        "update_pull_request_branch",
        "enable_pr_auto_merge",
        "disable_pr_auto_merge",
        "actions_run_trigger",
    }
)

# File-path-bearing write operations -- these can be confined to the host
# action's repository + allowed_scope, like local Edit/Write.
_GITHUB_FILE_SCOPED = frozenset({"create_or_update_file", "delete_file", "push_files"})

# Every other recognised GitHub tool (create_pull_request, create_branch,
# create_repository, fork_repository, issue/comment/review writes, ...)
# falls back to plain SCOPED_MUTATING: allowed only with an open host action
# bound to the same owner/repo, but with no per-file scope to check.

_SAFE_VERB_PREFIXES = ("get_", "list_", "search_", "find_", "fetch_", "show_", "read_", "describe_", "whoami")
_MUTATING_VERB_SUBSTRINGS = (
    "create",
    "update",
    "delete",
    "write",
    "push",
    "commit",
    "merge",
    "remove",
    "apply",
    "deploy",
    "publish",
    "upload",
    "put_",
    "set_",
    "add_",
    "run_",
    "trigger",
    "install",
    "buy_",
    "send_",
    "schedule",
    "unsubscribe",
    "subscribe",
)


def is_github_tool(tool_name: str) -> bool:
    if _GITHUB_PREFIX_PATTERN.match(tool_name):
        return True
    bare = tool_name
    return bare in _GITHUB_READ_ONLY or bare in _GITHUB_FINALIZE or bare in _GITHUB_FILE_SCOPED


def classify_github_tool(tool_name: str) -> tuple[str, str]:
    """Returns (category, bare_name). category is ALLOW, SCOPED_MUTATING (with
    file-path scope where applicable), or FINALIZE_MUTATING. An unrecognised
    GitHub tool name defaults to SCOPED_MUTATING -- fail closed within the
    GitHub namespace, never silently allowed just for being unfamiliar."""
    match = _GITHUB_PREFIX_PATTERN.match(tool_name)
    bare_name = match.group(1) if match else tool_name
    if bare_name in _GITHUB_READ_ONLY:
        return ALLOW, bare_name
    if bare_name in _GITHUB_FINALIZE:
        return FINALIZE_MUTATING, bare_name
    return SCOPED_MUTATING, bare_name


def is_github_file_scoped(bare_name: str) -> bool:
    return bare_name in _GITHUB_FILE_SCOPED


def classify_generic_mcp_tool(tool_name: str) -> str:
    """Conservative fallback for any MCP tool this module doesn't specifically
    recognise as GitHub. Read-verb-named tools (and anything with no
    recognisable mutate verb at all) are allowed; a name containing a
    write/mutate verb requires an open host action. This is a heuristic net
    over tool *names*, not a semantic guarantee -- see module docstring."""
    bare = tool_name.rsplit("__", 1)[-1].lower()
    if bare.startswith(_SAFE_VERB_PREFIXES):
        return ALLOW
    if any(verb in bare for verb in _MUTATING_VERB_SUBSTRINGS):
        return SCOPED_MUTATING
    return ALLOW


# The OSA control plane is the sanctioned path *through* the gate, so it can
# never be gated by it. osa_run_mission contains the substring "run" and would
# otherwise be classified as mutating -- which deadlocks the whole design: the
# only tool able to open a host action is refused because no host action is
# open. None of these five writes to the repository; they resolve, start,
# inspect and resume missions inside Runtime v2, which is the authority the
# gate defers to in the first place.
OSA_CONTROL_PLANE_TOOLS = frozenset(
    {
        "osa_resolve_skill",
        "osa_run_mission",
        "osa_get_mission",
        "osa_resume_mission",
        "osa_runtime_info",
    }
)


def is_osa_control_plane_tool(tool_name: str) -> bool:
    return tool_name.rsplit("__", 1)[-1].lower() in OSA_CONTROL_PLANE_TOOLS
