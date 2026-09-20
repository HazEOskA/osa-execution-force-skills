#!/usr/bin/env node

import { createHash } from "node:crypto";
import { resolve } from "node:path";
import { detectHosts, detectProject, chooseTargetHost } from "../src/detect.mjs";
import { getGitSnapshot } from "../src/git.mjs";
import { probeRuntime } from "../src/runtime.mjs";

const VERSION = "0.1.0";

function parseArgs(argv) {
  const args = { dryRun: false, json: false, help: false, runtimeUrl: null, agent: null };
  for (let i = 0; i < argv.length; i += 1) {
    const value = argv[i];
    if (value === "--dry-run") args.dryRun = true;
    else if (value === "--json") args.json = true;
    else if (value === "--help" || value === "-h") args.help = true;
    else if (value === "--runtime") args.runtimeUrl = argv[++i] || null;
    else if (value === "--agent") args.agent = argv[++i] || null;
    else throw new Error(`unknown argument: ${value}`);
  }
  return args;
}

function help() {
  console.log(`OSA Execution Force Bootstrap v${VERSION}\n\nUsage:\n  osa --dry-run [--json]\n  osa --dry-run --agent <codex|claude-code|cursor|osa-runtime|cli>\n  osa --dry-run --runtime <url>\n\nEnvironment:\n  OSA_RUNTIME_URL       RuntimeV2 HTTP base URL\n  OSA_ACTIONS_API_KEY   Bearer credential; never accepted as a CLI argument\n\nSafety:\n  v0.1 is dry-run only and performs no repository or host writes.`);
}

function canonical(value) {
  if (Array.isArray(value)) return value.map(canonical);
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.keys(value).sort().map((key) => [key, canonical(value[key])]));
  }
  return value;
}

function digest(value) {
  return createHash("sha256").update(JSON.stringify(canonical(value))).digest("hex");
}

function finalStatus(report) {
  const statuses = [
    report.git.status,
    report.host.selection.status,
    report.runtime.health.status,
    report.runtime.resolver.status,
    report.runtime.installPlan.status
  ];
  if (statuses.includes("FAIL") || statuses.includes("BLOCKED")) return "BLOCKED";
  if (statuses.every((status) => status === "PASS")) return "DRY_RUN_READY";
  return "UNKNOWN";
}

function human(report) {
  const mark = (status) => (status === "PASS" ? "✓" : status === "FAIL" || status === "BLOCKED" ? "✗" : "?");
  const selected = report.runtime.resolver.selectedStartingSkills;
  console.log(`\nOSA Execution Force Bootstrap v${VERSION}`);
  console.log(`${mark("PASS")} MODE            DRY_RUN`);
  console.log(`${mark(report.git.status)} GIT HEAD        ${report.git.head || "UNKNOWN"}`);
  console.log(`${mark(report.git.status)} WORKTREE        ${report.git.clean === "UNKNOWN" ? "UNKNOWN" : report.git.clean ? "CLEAN" : "DIRTY"}`);
  console.log(`${mark(report.host.selection.status)} HOST            ${report.host.selection.target || "UNKNOWN"}`);
  console.log(`${mark("PASS")} STACK           ${report.project.stack.length ? report.project.stack.join(", ") : "UNKNOWN"}`);
  console.log(`${mark(report.runtime.health.status)} RUNTIME         ${report.runtime.url || "UNKNOWN"}`);
  console.log(`${mark(report.runtime.resolver.status)} ROUTING         ${report.runtime.resolver.routingAction || "UNKNOWN"}`);
  console.log(`${mark(report.runtime.resolver.status)} SKILLS          ${Array.isArray(selected) && selected.length ? selected.join(", ") : "UNKNOWN"}`);
  console.log(`${mark(report.runtime.installPlan.status)} INSTALL PLAN    ${report.runtime.installPlan.status}`);
  console.log(`${mark(report.status === "DRY_RUN_READY" ? "PASS" : report.status)} STATUS          ${report.status}`);
  console.log(`  FINGERPRINT     ${report.fingerprint}\n`);
}

async function main() {
  let args;
  try {
    args = parseArgs(process.argv.slice(2));
  } catch (error) {
    console.error(`OSA bootstrap: ${error.message}`);
    process.exitCode = 2;
    return;
  }

  if (args.help) {
    help();
    return;
  }
  if (!args.dryRun) {
    console.error("OSA bootstrap v0.1 is fail-closed: pass --dry-run. No changes were made.");
    process.exitCode = 2;
    return;
  }

  const projectDir = resolve(process.cwd());
  const project = detectProject(projectDir);
  const detectedHosts = detectHosts(projectDir);
  const selection = chooseTargetHost(detectedHosts, args.agent);
  const git = getGitSnapshot(projectDir);
  const fingerprintInput = {
    project,
    host: { detected: detectedHosts, selection },
    git: {
      root: git.root,
      head: git.head,
      branch: git.branch,
      clean: git.clean,
      remote: git.remote
    }
  };
  const fingerprint = digest(fingerprintInput);

  const runtime = await probeRuntime({
    runtimeUrl: args.runtimeUrl || process.env.OSA_RUNTIME_URL || null,
    token: process.env.OSA_ACTIONS_API_KEY || null,
    fingerprint: {
      project,
      host: { detected: detectedHosts },
      git
    },
    targetHost: selection.target
  });

  const report = {
    schemaVersion: "osa-bootstrap.v0.1",
    version: VERSION,
    mode: "DRY_RUN",
    project: { root: projectDir, ...project },
    host: { detected: detectedHosts, selection },
    git,
    fingerprint,
    runtime,
    status: "UNKNOWN"
  };
  report.status = finalStatus(report);

  if (args.json) console.log(JSON.stringify(report, null, 2));
  else human(report);
}

await main();
