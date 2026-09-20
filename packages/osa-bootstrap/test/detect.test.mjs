import assert from "node:assert/strict";
import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { chooseTargetHost, detectHosts, detectProject } from "../src/detect.mjs";

test("detectProject returns deterministic stack facts from files and dependencies", () => {
  const dir = mkdtempSync(join(tmpdir(), "osa-bootstrap-"));
  try {
    writeFileSync(
      join(dir, "package.json"),
      JSON.stringify({ dependencies: { next: "1", react: "1", "@supabase/supabase-js": "1" }, devDependencies: { typescript: "1" } })
    );
    writeFileSync(join(dir, "Dockerfile"), "FROM node:22\n");
    mkdirSync(join(dir, ".github", "workflows"), { recursive: true });

    const result = detectProject(dir);
    assert.deepEqual(result.stack, ["Docker", "GitHub Actions", "Next.js", "React", "Supabase", "TypeScript"]);
    assert.ok(result.signals.some((signal) => signal.value === "next"));
    assert.ok(result.signals.some((signal) => signal.value === "Dockerfile"));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("detectHosts observes project-local host directories without inventing a target", () => {
  const dir = mkdtempSync(join(tmpdir(), "osa-bootstrap-hosts-"));
  const home = mkdtempSync(join(tmpdir(), "osa-bootstrap-home-"));
  try {
    mkdirSync(join(dir, ".claude"));
    mkdirSync(join(dir, ".cursor"));
    const hosts = detectHosts(dir, home);
    assert.deepEqual(hosts, ["claude-code", "cursor"]);
    assert.equal(chooseTargetHost(hosts).status, "UNKNOWN");
    assert.deepEqual(chooseTargetHost(hosts, "cursor"), {
      status: "PASS",
      target: "cursor",
      reason: "explicit --agent"
    });
  } finally {
    rmSync(dir, { recursive: true, force: true });
    rmSync(home, { recursive: true, force: true });
  }
});

test("unsupported explicit hosts fail closed", () => {
  assert.equal(chooseTargetHost([], "made-up-host").status, "FAIL");
});
