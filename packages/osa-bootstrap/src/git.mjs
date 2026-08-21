import { spawnSync } from "node:child_process";

function git(args, cwd) {
  const result = spawnSync("git", args, {
    cwd,
    encoding: "utf8",
    shell: false,
    windowsHide: true,
    timeout: 5000,
    maxBuffer: 1024 * 1024
  });
  if (result.error || result.status !== 0) return null;
  return (result.stdout || "").trim();
}

export function getGitSnapshot(projectDir = process.cwd()) {
  const root = git(["rev-parse", "--show-toplevel"], projectDir);
  if (!root) {
    return {
      status: "UNKNOWN",
      root: null,
      head: null,
      branch: null,
      clean: "UNKNOWN",
      remote: null,
      reason: "not a readable Git worktree"
    };
  }

  const head = git(["rev-parse", "HEAD"], root);
  const branch = git(["branch", "--show-current"], root) || "DETACHED";
  const porcelain = git(["status", "--porcelain=v1", "--untracked-files=normal"], root);
  const remote = git(["config", "--get", "remote.origin.url"], root);

  return {
    status: head && porcelain !== null ? "PASS" : "UNKNOWN",
    root,
    head: head || null,
    branch,
    clean: porcelain === null ? "UNKNOWN" : porcelain.length === 0,
    remote: remote || null,
    reason: head ? null : "HEAD unavailable"
  };
}
