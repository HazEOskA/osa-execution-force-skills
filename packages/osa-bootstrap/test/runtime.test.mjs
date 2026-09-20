import assert from "node:assert/strict";
import { createServer } from "node:http";
import test from "node:test";
import { probeRuntime } from "../src/runtime.mjs";

function listen(server) {
  return new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      resolve(`http://127.0.0.1:${address.port}`);
    });
  });
}

function close(server) {
  return new Promise((resolve, reject) => server.close((error) => (error ? reject(error) : resolve())));
}

function body(req) {
  return new Promise((resolve) => {
    let raw = "";
    req.setEncoding("utf8");
    req.on("data", (chunk) => { raw += chunk; });
    req.on("end", () => resolve(raw ? JSON.parse(raw) : null));
  });
}

test("probeRuntime delegates selection and install planning to canonical RuntimeV2 endpoints", async () => {
  const seen = [];
  const server = createServer(async (req, res) => {
    seen.push({ method: req.method, url: req.url, authorization: req.headers.authorization || null });
    res.setHeader("content-type", "application/json");

    if (req.method === "GET" && req.url === "/health") {
      res.end(JSON.stringify({ status: "ok", service: "osa-execution-force" }));
      return;
    }

    if (req.method === "POST" && req.url === "/api/v2/skills/resolve") {
      assert.equal(req.headers.authorization, "Bearer test-key");
      const payload = await body(req);
      assert.equal(payload.requested_operation, "bootstrap.dry-run");
      assert.equal(payload.context.known_facts.bootstrap_mode, "DRY_RUN");
      res.end(JSON.stringify({
        ranked_candidates: [],
        selected_starting_skills: ["backend.platform-engineering"],
        capability_paths: [],
        dependencies: [],
        conflicts: [],
        precedence: [],
        effective_permission: "GREEN",
        routing_action: "INVOKE",
        abstain: false,
        reason: "fixture"
      }));
      return;
    }

    if (req.method === "POST" && req.url === "/api/v1/install/plan") {
      assert.equal(req.headers.authorization, "Bearer test-key");
      const payload = await body(req);
      assert.deepEqual(payload, { skill_id: "backend.platform-engineering", runtime: "claude-code" });
      res.end(JSON.stringify({
        wynik: "PASS",
        skill_id: payload.skill_id,
        runtime: payload.runtime,
        wymaga_approval: false,
        operacje: [{ kolejnosc: 1, skill_id: payload.skill_id, wersja: "1.0.0", checksum_pakietu: "a".repeat(64), uprawnienie: "GREEN" }]
      }));
      return;
    }

    res.statusCode = 404;
    res.end(JSON.stringify({ detail: "not found" }));
  });

  const url = await listen(server);
  try {
    const result = await probeRuntime({
      runtimeUrl: url,
      token: "test-key",
      targetHost: "claude-code",
      fingerprint: {
        project: { stack: ["Python"] },
        host: { detected: ["claude-code"] },
        git: { head: "abcdef1", clean: true, remote: "git@example/repo.git", root: "/repo" }
      }
    });

    assert.equal(result.health.status, "PASS");
    assert.equal(result.resolver.status, "PASS");
    assert.deepEqual(result.resolver.selectedStartingSkills, ["backend.platform-engineering"]);
    assert.equal(result.installPlan.status, "PASS");
    assert.equal(result.installPlan.plans.length, 1);
    assert.deepEqual(seen.map((item) => `${item.method} ${item.url}`), [
      "GET /health",
      "POST /api/v2/skills/resolve",
      "POST /api/v1/install/plan"
    ]);
  } finally {
    await close(server);
  }
});

test("probeRuntime keeps resolver UNKNOWN when auth evidence is absent", async () => {
  const server = createServer((req, res) => {
    res.setHeader("content-type", "application/json");
    if (req.url === "/health") res.end(JSON.stringify({ status: "ok" }));
    else { res.statusCode = 500; res.end(JSON.stringify({ detail: "unexpected" })); }
  });
  const url = await listen(server);
  try {
    const result = await probeRuntime({
      runtimeUrl: url,
      token: null,
      targetHost: "codex",
      fingerprint: { project: { stack: [] }, host: { detected: [] }, git: { head: null, clean: "UNKNOWN", remote: null, root: null } }
    });
    assert.equal(result.health.status, "PASS");
    assert.equal(result.resolver.status, "UNKNOWN");
    assert.equal(result.installPlan.status, "UNKNOWN");
  } finally {
    await close(server);
  }
});
