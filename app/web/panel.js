"use strict";

const widoki = [
  ["przeglad", "Przegląd systemu"],
  ["skillsy", "Skillsy"],
  ["skill", "Szczegóły skilla"],
  ["narzedzia", "Narzędzia"],
  ["instalacje", "Instalacje"],
  ["aktualizacje", "Aktualizacje"],
  ["misje", "Misje"],
  ["dowody", "Dowody"],
  ["scorecard", "Scorecard 80/80"],
  ["luka", "Luka rozwojowa"],
  ["approvale", "Approvale"],
  ["rollbacki", "Rollbacki"],
  ["bezpieczenstwo", "Bezpieczeństwo"],
  ["raport", "Raport tygodniowy"],
  ["backend", "Stan backendu"],
];

const stan = {
  token: sessionStorage.getItem("osa_api_key") || "",
  widok: "przeglad",
  skillId: "backend.platform-engineering",
};

const navigation = document.querySelector("#navigation");
const content = document.querySelector("#content");
const authPanel = document.querySelector("#auth-panel");
const authForm = document.querySelector("#auth-form");
const authError = document.querySelector("#auth-error");
const pageTitle = document.querySelector("#page-title");
const logoutButton = document.querySelector("#logout-button");
const connectionDot = document.querySelector("#connection-dot");
const connectionLabel = document.querySelector("#connection-label");

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function button(label, action, variant = "secondary") {
  const node = element("button", `button ${variant} small`, label);
  node.type = "button";
  node.addEventListener("click", action);
  return node;
}

function card(label, value) {
  const node = element("article", "card");
  node.append(element("div", "label", label), element("div", "value", value));
  return node;
}

function empty(message) {
  return element("div", "empty", message);
}

function badge(value) {
  const normalized = String(value ?? "UNKNOWN");
  const labels = {
    PASS: "ZALICZONY", FAIL: "NIEZALICZONY", FAILED: "NIEPOWODZENIE",
    PARTIAL: "CZĘŚCIOWY", BLOCKED: "ZABLOKOWANY", VERIFIED: "ZWERYFIKOWANY",
    UNVERIFIED: "NIEZWERYFIKOWANY", REJECTED: "ODRZUCONY", PLANNED: "PLANOWANA",
    ACTIVE: "AKTYWNA", COMPLETED: "ZAKOŃCZONA", GREEN: "GREEN", YELLOW: "YELLOW",
    RED: "RED", BLACK: "BLACK", ZUŻYTY: "ZUŻYTY", AKTYWNY: "AKTYWNY",
    UNVERIFIED_IN_CURRENT_DATASET: "BRAK ZWERYFIKOWANYCH DANYCH",
  };
  const type = ["PASS", "VERIFIED", "COMPLETED", "ok", "aktywny"].includes(normalized)
    ? "pass"
    : ["FAIL", "FAILED", "BLOCKED", "REJECTED"].includes(normalized)
      ? "fail"
      : "";
  return element("span", `badge ${type}`, labels[normalized] || normalized);
}

function table(headers, rows) {
  if (!rows.length) return empty("Brak danych do wyświetlenia.");
  const wrapper = element("div", "table-wrap");
  const tableNode = element("table");
  const head = element("thead");
  const headRow = element("tr");
  headers.forEach(([label]) => headRow.append(element("th", "", label)));
  head.append(headRow);
  const body = element("tbody");
  rows.forEach((row) => {
    const tr = element("tr");
    headers.forEach(([, key, renderer]) => {
      const td = element("td");
      const rendered = renderer ? renderer(row[key], row) : String(row[key] ?? "—");
      td.append(rendered instanceof Node ? rendered : document.createTextNode(rendered));
      tr.append(td);
    });
    body.append(tr);
  });
  tableNode.append(head, body);
  wrapper.append(tableNode);
  return wrapper;
}

async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  headers.set("Authorization", `Bearer ${stan.token}`);
  if (options.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  const response = await fetch(path, { ...options, headers });
  if (!response.ok) {
    let message = `Błąd HTTP ${response.status}`;
    try {
      const payload = await response.json();
      message = typeof payload.detail === "string" ? payload.detail : JSON.stringify(payload.detail);
    } catch (_) {
      message = `Backend zwrócił kod ${response.status}.`;
    }
    throw new Error(message);
  }
  return response.json();
}

function ustawPolaczenie(connected) {
  connectionDot.classList.toggle("connected", connected);
  connectionLabel.textContent = connected ? "Backend połączony" : "Brak połączenia";
  authPanel.hidden = connected;
  content.hidden = !connected;
  logoutButton.hidden = !connected;
}

function budujNawigacje() {
  navigation.replaceChildren();
  widoki.forEach(([id, label]) => {
    const node = element("button", `nav-button ${stan.widok === id ? "active" : ""}`, label);
    node.type = "button";
    node.addEventListener("click", () => {
      stan.widok = id;
      render();
    });
    navigation.append(node);
  });
}

function section(title, child) {
  const node = element("section", "section");
  node.append(element("h2", "", title), child);
  return node;
}

async function przeglad() {
  const [dashboard, registry, score] = await Promise.all([
    api("/api/v1/dashboard"),
    api("/api/v1/registry/report"),
    api("/api/v1/scorecard"),
  ]);
  const grid = element("div", "grid");
  grid.append(
    card("Skillsy", registry.liczba_skillsow),
    card("Narzędzia", registry.liczba_narzedzi),
    card("Misje", dashboard.missions),
    card("Wynik", `${score.points}/${score.max_points}`),
  );
  const state = element("div", "grid two section");
  state.append(card("Polityka", dashboard.policy_state), card("Checksum registry", registry.checksum_registry));
  return [grid, state];
}

async function skillsy() {
  const skills = await api("/api/v1/skills");
  return [
    table(
      [
        ["Nazwa", "nazwa"],
        ["ID", "id"],
        ["Wersja", "wersja"],
        ["Uprawnienie", "uprawnienie", badge],
        ["Akcja", "id", (value) => button("Otwórz", () => { stan.skillId = value; stan.widok = "skill"; render(); })],
      ],
      skills,
    ),
  ];
}

async function szczegoly() {
  const skill = await api(`/api/v1/skills/${stan.skillId}`);
  const grid = element("div", "grid");
  grid.append(card("Nazwa", skill.nazwa), card("Wersja", skill.wersja), card("Kategoria", skill.kategoria), card("Uprawnienie", skill.uprawnienie));
  const details = element("div", "grid two section");
  details.append(card("Runtime’y", skill.runtime.join(", ")), card("Narzędzia", skill.narzedzia.join(", ")));
  const description = element("article", "card section");
  description.append(element("h2", "", "Opis"), element("p", "muted", skill.opis), element("div", "code", `Checksum: ${skill.checksum_pakietu}`));
  return [grid, details, description];
}

async function narzedzia() {
  const tools = await api("/api/v1/tools");
  return [table([["ID", "id"], ["Uprawnienie", "permission", badge], ["Opis", "description"]], tools)];
}

async function instalacje() {
  const skills = await api("/api/v1/skills");
  const toolbar = element("div", "toolbar");
  const select = element("select");
  skills.forEach((skill) => {
    const option = element("option", "", `${skill.nazwa} — ${skill.id}`);
    option.value = skill.id;
    if (skill.id === stan.skillId) option.selected = true;
    select.append(option);
  });
  const output = element("div", "empty", "Wybierz skill i wygeneruj rzeczywisty plan instalacji.");
  toolbar.append(select, button("Generuj plan", async () => {
    stan.skillId = select.value;
    output.className = "code";
    output.textContent = "Trwa generowanie planu…";
    try {
      const plan = await api("/api/v1/install/plan", { method: "POST", body: JSON.stringify({ skill_id: select.value, runtime: "codex" }) });
      output.textContent = JSON.stringify(plan, null, 2);
    } catch (error) { output.textContent = error.message; }
  }, "primary"));
  return [toolbar, output];
}

async function aktualizacje() {
  const data = await api("/api/v1/updates");
  return [table([["Skill", "skill_id"], ["Najnowsza wersja", "najnowsza_wersja"], ["Checksum", "checksum_pakietu"]], data.aktualizacje)];
}

async function misje() {
  const rows = await api("/api/v1/missions");
  return [table([["Tytuł", "title"], ["Status", "status", badge], ["Trudność", "difficulty"], ["Aktualizacja", "updated_at"]], rows)];
}

async function dowody() {
  const rows = await api("/api/v1/evidence");
  return [table([["Typ", "evidence_type"], ["Wynik", "result", badge], ["Weryfikacja", "verification_status", badge], ["Aktor", "actor_id"], ["Commit", "commit_sha"]], rows)];
}

async function scorecard() {
  const data = await api("/api/v1/scorecard");
  const summary = element("div", "grid");
  summary.append(card("Punkty", data.points), card("Maksimum", data.max_points), card("Domeny", data.domains.length), card("Reguła", "Tylko VERIFIED + PASS"));
  const rows = data.domains.map((domain) => ({ ...domain, wynik: `${domain.score}/${domain.max_score}` }));
  return [summary, section("Domeny", table([["Domena", "nazwa"], ["Wynik", "wynik"], ["Status", "status", badge], ["Dowody", "verified_evidence_count"]], rows))];
}

async function luka() {
  const data = await api("/api/v1/upgrade-gap");
  const grid = element("div", "grid two");
  grid.append(card("Domena", data.domain_id), card("Zweryfikowany wynik", data.verified_score));
  const mission = element("div", "code section", JSON.stringify(data.mission, null, 2));
  return [grid, section("Następna misja", mission)];
}

async function approvale() {
  const rows = await api("/api/v1/approvals");
  return [table([["Akcja", "action"], ["Środowisko", "environment"], ["Aktor", "actor_id"], ["Status", "status", badge], ["Wygasa", "expires_at"]], rows)];
}

async function rollbacki() {
  const rows = await api("/api/v1/rollbacks");
  return [table([["Typ", "rollback_type"], ["Środowisko", "environment"], ["Status", "status", badge], ["Commit", "commit_sha"]], rows)];
}

async function bezpieczenstwo() {
  const data = await api("/api/v1/security/status");
  const grid = element("div", "grid");
  Object.entries(data.kontrole).forEach(([key, value]) => grid.append(card(key, value ? "AKTYWNE" : "NIEAKTYWNE")));
  return [grid, section("Polityka", element("div", "code", JSON.stringify(data.polityka, null, 2)))];
}

async function raport() {
  const data = await api("/api/v1/weekly-report");
  const grid = element("div", "grid");
  grid.append(card("Misje", data.misje), card("Dowody", data.dowody), card("VERIFIED + PASS", data.zweryfikowane_pass), card("Scorecard", `${data.scorecard.points}/${data.scorecard.max_points}`));
  return [grid, section("Okres raportu", element("div", "code", `${data.okres_od}\n${data.okres_do}`))];
}

async function backend() {
  const [health, auth, registry] = await Promise.all([fetch("/health").then((r) => r.json()), api("/api/v1/auth/status"), api("/api/v1/registry/report")]);
  const grid = element("div", "grid");
  grid.append(card("Usługa", health.service), card("Wersja", health.version), card("Stan", health.status), card("Uwierzytelnienie", auth.uwierzytelniony ? "AKTYWNE" : "NIEAKTYWNE"));
  return [grid, section("Registry", element("div", "code", JSON.stringify(registry, null, 2)))];
}

const renderery = { przeglad, skillsy, skill: szczegoly, narzedzia, instalacje, aktualizacje, misje, dowody, scorecard, luka, approvale, rollbacki, bezpieczenstwo, raport, backend };

async function render() {
  budujNawigacje();
  pageTitle.textContent = widoki.find(([id]) => id === stan.widok)?.[1] || "Panel operatora";
  content.replaceChildren(element("div", "empty", "Ładowanie danych…"));
  try {
    const nodes = await renderery[stan.widok]();
    content.replaceChildren(...nodes);
  } catch (error) {
    content.replaceChildren(empty(`Nie można załadować ekranu: ${error.message}`));
    if (String(error.message).includes("401")) ustawPolaczenie(false);
  }
}

authForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  authError.textContent = "";
  stan.token = document.querySelector("#api-key").value.trim();
  try {
    await api("/api/v1/auth/status");
    sessionStorage.setItem("osa_api_key", stan.token);
    ustawPolaczenie(true);
    render();
  } catch (error) {
    stan.token = "";
    authError.textContent = `Połączenie odrzucone: ${error.message}`;
  }
});

logoutButton.addEventListener("click", () => {
  stan.token = "";
  sessionStorage.removeItem("osa_api_key");
  document.querySelector("#api-key").value = "";
  ustawPolaczenie(false);
});

if (stan.token) {
  api("/api/v1/auth/status")
    .then(() => { ustawPolaczenie(true); render(); })
    .catch(() => { stan.token = ""; sessionStorage.removeItem("osa_api_key"); ustawPolaczenie(false); });
} else {
  ustawPolaczenie(false);
}

budujNawigacje();
