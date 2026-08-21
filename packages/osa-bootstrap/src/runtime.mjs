function cleanBaseUrl(value) {
  return value ? value.trim().replace(/\/+$/, "") : null;
}

async function jsonRequest(url, options = {}, timeoutMs = 6000) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(url, { ...options, signal: controller.signal });
    let body = null;
    try {
      body = await response.json();
    } catch {
      body = null;
    }
    return { ok: response.ok, status: response.status, body };
  } catch (error) {
    return { ok: false, status: null, body: null, error: error?.message || String(error) };
  } finally {
    clearTimeout(timeout);
  }
}

function authHeaders(token) {
  return {
    "content-type": "application/json",
    authorization: `Bearer ${token}`
  };
}

export async function probeRuntime({ runtimeUrl, token, fingerprint, targetHost }) {
  const baseUrl = cleanBaseUrl(runtimeUrl);
  if (!baseUrl) {
    return {
      status: "UNKNOWN",
      url: null,
      health: { status: "UNKNOWN", reason: "OSA_RUNTIME_URL not set" },
      resolver: { status: "UNKNOWN", reason: "runtime URL unavailable" },
      installPlan: { status: "UNKNOWN", reason: "runtime URL unavailable", plans: [] }
    };
  }

  const healthResponse = await jsonRequest(`${baseUrl}/health`);
  const health = healthResponse.ok
    ? { status: "PASS", httpStatus: healthResponse.status, body: healthResponse.body }
    : {
        status: "FAIL",
        httpStatus: healthResponse.status,
        reason: healthResponse.error || `HTTP ${healthResponse.status ?? "UNKNOWN"}`
      };

  if (!healthResponse.ok) {
    return {
      status: "FAIL",
      url: baseUrl,
      health,
      resolver: { status: "UNKNOWN", reason: "health probe failed" },
      installPlan: { status: "UNKNOWN", reason: "health probe failed", plans: [] }
    };
  }

  if (!token) {
    return {
      status: "PASS",
      url: baseUrl,
      health,
      resolver: { status: "UNKNOWN", reason: "OSA_ACTIONS_API_KEY not set" },
      installPlan: { status: "UNKNOWN", reason: "resolver unavailable without API key", plans: [] }
    };
  }

  const task = [
    "Select the minimal sufficient OSA skill set for a read-only bootstrap dry-run.",
    `Detected stack: ${fingerprint.project.stack.length ? fingerprint.project.stack.join(", ") : "UNKNOWN"}.`,
    `Detected hosts: ${fingerprint.host.detected.length ? fingerprint.host.detected.join(", ") : "UNKNOWN"}.`,
    "Do not execute or mutate anything. Missing evidence must remain UNKNOWN."
  ].join(" ");

  const resolveResponse = await jsonRequest(`${baseUrl}/api/v2/skills/resolve`, {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify({
      task,
      goal: "Prepare a truthful OSA bootstrap dry-run plan without modifying repository or host configuration.",
      context: {
        constraints: ["dry-run only", "no file writes", "no host configuration changes"],
        requirements: ["minimal sufficient skill set", "no execution claim without evidence"],
        decisions: [],
        known_facts: {
          bootstrap_mode: "DRY_RUN",
          detected_stack: fingerprint.project.stack,
          detected_hosts: fingerprint.host.detected,
          git_head: fingerprint.git.head || "UNKNOWN",
          working_tree_clean: fingerprint.git.clean
        },
        repository: fingerprint.git.remote || fingerprint.git.root || null
      },
      environment: "development",
      requested_operation: "bootstrap.dry-run"
    })
  });

  if (!resolveResponse.ok || !resolveResponse.body) {
    return {
      status: "PASS",
      url: baseUrl,
      health,
      resolver: {
        status: "FAIL",
        httpStatus: resolveResponse.status,
        reason: resolveResponse.error || resolveResponse.body?.detail || `HTTP ${resolveResponse.status ?? "UNKNOWN"}`
      },
      installPlan: { status: "UNKNOWN", reason: "resolver did not return a valid plan", plans: [] }
    };
  }

  const resolution = resolveResponse.body;
  const selected = Array.isArray(resolution.selected_starting_skills)
    ? resolution.selected_starting_skills
    : [];
  const resolver = {
    status: "PASS",
    routingAction: resolution.routing_action || "UNKNOWN",
    effectivePermission: resolution.effective_permission || "UNKNOWN",
    selectedStartingSkills: selected,
    reason: resolution.reason || null
  };

  if (!targetHost) {
    return {
      status: "PASS",
      url: baseUrl,
      health,
      resolver,
      installPlan: { status: "UNKNOWN", reason: "target host unresolved", plans: [] }
    };
  }

  if (selected.length === 0) {
    return {
      status: "PASS",
      url: baseUrl,
      health,
      resolver,
      installPlan: {
        status: resolution.routing_action === "ABSTAIN" ? "BLOCKED" : "UNKNOWN",
        reason: "RuntimeV2 selected no starting skills",
        plans: []
      }
    };
  }

  const plans = [];
  for (const skillId of selected) {
    const planResponse = await jsonRequest(`${baseUrl}/api/v1/install/plan`, {
      method: "POST",
      headers: authHeaders(token),
      body: JSON.stringify({ skill_id: skillId, runtime: targetHost })
    });
    if (!planResponse.ok || !planResponse.body) {
      plans.push({
        skillId,
        status: "FAIL",
        httpStatus: planResponse.status,
        reason: planResponse.error || planResponse.body?.detail || `HTTP ${planResponse.status ?? "UNKNOWN"}`
      });
      continue;
    }
    plans.push({ skillId, status: "PASS", plan: planResponse.body });
  }

  const installStatus = plans.every((plan) => plan.status === "PASS") ? "PASS" : "FAIL";
  return {
    status: "PASS",
    url: baseUrl,
    health,
    resolver,
    installPlan: { status: installStatus, runtime: targetHost, plans }
  };
}
