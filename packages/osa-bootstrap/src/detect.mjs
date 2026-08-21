import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";

const PACKAGE_SIGNALS = [
  ["next", "Next.js"],
  ["react", "React"],
  ["vue", "Vue"],
  ["nuxt", "Nuxt"],
  ["svelte", "Svelte"],
  ["@sveltejs/kit", "SvelteKit"],
  ["@angular/core", "Angular"],
  ["typescript", "TypeScript"],
  ["tailwindcss", "Tailwind CSS"],
  ["@supabase/supabase-js", "Supabase"],
  ["prisma", "Prisma"],
  ["@prisma/client", "Prisma"],
  ["express", "Express"],
  ["fastify", "Fastify"],
  ["@nestjs/core", "NestJS"],
  ["vite", "Vite"],
  ["expo", "Expo"],
  ["react-native", "React Native"],
  ["hardhat", "Hardhat"]
];

const FILE_SIGNALS = [
  ["pyproject.toml", "Python"],
  ["requirements.txt", "Python"],
  ["uv.lock", "Python"],
  ["go.mod", "Go"],
  ["Cargo.toml", "Rust"],
  ["pom.xml", "Java/Maven"],
  ["build.gradle", "Gradle"],
  ["build.gradle.kts", "Gradle"],
  ["Dockerfile", "Docker"],
  ["docker-compose.yml", "Docker Compose"],
  ["docker-compose.yaml", "Docker Compose"],
  ["terraform.tf", "Terraform"],
  ["main.tf", "Terraform"]
];

function readJson(path) {
  try {
    return JSON.parse(readFileSync(path, "utf8"));
  } catch {
    return null;
  }
}

function packageNames(pkg) {
  if (!pkg) return new Set();
  return new Set([
    ...Object.keys(pkg.dependencies || {}),
    ...Object.keys(pkg.devDependencies || {}),
    ...Object.keys(pkg.peerDependencies || {})
  ]);
}

export function detectProject(projectDir = process.cwd()) {
  const stack = new Set();
  const signals = [];
  const pkg = readJson(join(projectDir, "package.json"));
  const packages = packageNames(pkg);

  for (const [name, technology] of PACKAGE_SIGNALS) {
    if (!packages.has(name)) continue;
    stack.add(technology);
    signals.push({ type: "package", value: name, technology });
  }

  for (const [file, technology] of FILE_SIGNALS) {
    if (!existsSync(join(projectDir, file))) continue;
    stack.add(technology);
    signals.push({ type: "file", value: file, technology });
  }

  if (existsSync(join(projectDir, ".github", "workflows"))) {
    stack.add("GitHub Actions");
    signals.push({ type: "directory", value: ".github/workflows", technology: "GitHub Actions" });
  }

  if (existsSync(join(projectDir, ".mcp.json"))) {
    stack.add("MCP");
    signals.push({ type: "file", value: ".mcp.json", technology: "MCP" });
  }

  return {
    stack: [...stack].sort(),
    signals: signals.sort((a, b) => `${a.type}:${a.value}`.localeCompare(`${b.type}:${b.value}`))
  };
}

export function detectHosts(projectDir = process.cwd(), home = homedir()) {
  const detected = new Set();
  const candidates = [
    ["claude-code", [join(projectDir, ".claude"), join(home, ".claude")]],
    ["codex", [join(projectDir, ".codex"), join(home, ".codex")]],
    ["cursor", [join(projectDir, ".cursor"), join(home, ".cursor")]],
    ["osa-runtime", [join(projectDir, ".osa-runtime"), join(home, ".osa-runtime")]]
  ];

  for (const [runtime, paths] of candidates) {
    if (paths.some((path) => existsSync(path))) detected.add(runtime);
  }

  return [...detected].sort();
}

export function chooseTargetHost(detectedHosts, requestedHost = null) {
  const allowed = new Set(["codex", "claude-code", "cursor", "osa-runtime", "cli"]);
  if (requestedHost) {
    if (!allowed.has(requestedHost)) {
      return { status: "FAIL", target: null, reason: `unsupported host: ${requestedHost}` };
    }
    return { status: "PASS", target: requestedHost, reason: "explicit --agent" };
  }
  if (detectedHosts.length === 1) {
    return { status: "PASS", target: detectedHosts[0], reason: "single detected host" };
  }
  if (detectedHosts.length === 0) {
    return { status: "UNKNOWN", target: null, reason: "no supported host detected" };
  }
  return {
    status: "UNKNOWN",
    target: null,
    reason: `multiple hosts detected: ${detectedHosts.join(", ")}; use --agent`
  };
}
