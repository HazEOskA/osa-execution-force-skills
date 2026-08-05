import { api } from '@appdeploy/client';

import './styles.css';

type Health = {
  status: string;
  sourceOfTruth: string;
  sourceCommitSha: string;
  skillCount: number;
  validation: string;
};

type ResolveResult = {
  status: string;
  validation: string;
  selectedSkill: {
    id: string;
    permission: string;
    tools: string[];
    score: number;
    matchedTerms: string[];
  };
  evidence: {
    sourceCommitSha: string;
    registrySha256: string;
  };
};

type ContractResult = {
  contract: { content: string; sha256: string };
  manifest: { content: string; sha256: string };
};

type SkillListResult = {
  skills: Array<{ id: string }>;
  evidence: { sourceCommitSha: string };
};

type OpenApiResult = {
  openapi: string;
  info: { title: string; version: string };
  paths: Record<string, unknown>;
};

const app = document.querySelector<HTMLDivElement>('#app');
if (!app) throw new Error('Brak kontenera aplikacji');

app.innerHTML = `
  <main class="min-h-screen bg-slate-950 text-slate-100">
    <section class="mx-auto flex min-h-screen max-w-5xl flex-col px-4 py-6 sm:px-8 sm:py-10">
      <header class="mb-8 flex flex-col gap-4 border-b border-amber-400/20 pb-6 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p class="mb-2 font-mono text-xs uppercase tracking-[0.3em] text-amber-300">OSA Execution Force</p>
          <h1 class="max-w-3xl font-serif text-3xl font-bold leading-tight sm:text-5xl">Kanoniczny router skillsów</h1>
          <p class="mt-3 max-w-2xl text-sm leading-6 text-slate-400 sm:text-base">Każde rozstrzygnięcie czyta aktualny <code>main</code>, przypina commit SHA i zwraca dokładny kontrakt z repozytorium.</p>
        </div>
        <div class="flex min-w-[16rem] flex-col gap-2">
          <div id="health" class="rounded-xl border border-slate-700 bg-slate-900/80 px-4 py-3 font-mono text-xs text-slate-400">Sprawdzam backend…</div>
          <button id="self-check-button" type="button" class="rounded-xl border border-emerald-400/40 bg-emerald-950/40 px-4 py-2 font-mono text-xs font-bold uppercase tracking-[0.12em] text-emerald-200 transition hover:border-emerald-300 hover:bg-emerald-900/50 disabled:cursor-not-allowed disabled:opacity-50">Pełny self-check API</button>
        </div>
      </header>

      <section id="diagnostic" class="mb-6 hidden rounded-xl border border-emerald-400/30 bg-emerald-950/30 p-4 font-mono text-xs text-emerald-100" aria-live="polite"></section>

      <form id="resolver-form" class="rounded-2xl border border-slate-800 bg-slate-900/70 p-4 shadow-2xl shadow-black/30 sm:p-6">
        <label for="intent" class="mb-3 block font-mono text-xs uppercase tracking-[0.2em] text-emerald-300">Intencja użytkownika</label>
        <textarea id="intent" maxlength="2000" rows="5" class="w-full resize-y rounded-xl border border-slate-700 bg-slate-950 px-4 py-3 text-base leading-6 text-slate-100 outline-none transition focus:border-emerald-400 focus:ring-2 focus:ring-emerald-400/20" placeholder="Np. sprawdź repo, znajdź root cause i zweryfikuj poprawkę dowodami"></textarea>
        <div class="mt-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <p class="text-xs text-slate-500">Tryb tylko do odczytu. Brak wykonania i brak zmian stanu.</p>
          <button id="resolve-button" type="submit" class="rounded-xl bg-amber-300 px-5 py-3 font-bold text-slate-950 transition hover:bg-amber-200 disabled:cursor-not-allowed disabled:opacity-50">Rozstrzygnij skill</button>
        </div>
      </form>

      <section id="result" class="mt-6 hidden rounded-2xl border border-slate-800 bg-slate-900/70 p-4 sm:p-6" aria-live="polite"></section>
      <section id="error" class="mt-6 hidden rounded-xl border border-red-500/40 bg-red-950/40 p-4 text-sm text-red-200" aria-live="assertive"></section>
    </section>
  </main>
`;

const healthElement = document.querySelector<HTMLDivElement>('#health');
const diagnosticElement = document.querySelector<HTMLElement>('#diagnostic');
const selfCheckButton = document.querySelector<HTMLButtonElement>('#self-check-button');
const form = document.querySelector<HTMLFormElement>('#resolver-form');
const intentInput = document.querySelector<HTMLTextAreaElement>('#intent');
const resolveButton = document.querySelector<HTMLButtonElement>('#resolve-button');
const resultElement = document.querySelector<HTMLElement>('#result');
const errorElement = document.querySelector<HTMLElement>('#error');

if (!healthElement || !diagnosticElement || !selfCheckButton || !form || !intentInput || !resolveButton || !resultElement || !errorElement) {
  throw new Error('Niekompletny interfejs aplikacji');
}

function escapeHtml(value: string): string {
  return value.replace(/[&<>'"]/g, (character) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    "'": '&#39;',
    '"': '&quot;',
  })[character] ?? character);
}

function shortSha(value: string): string {
  return value.length > 12 ? value.slice(0, 12) : value;
}

function showError(message: string): void {
  errorElement.textContent = message;
  errorElement.classList.remove('hidden');
}

function clearError(): void {
  errorElement.textContent = '';
  errorElement.classList.add('hidden');
}

async function loadHealth(): Promise<void> {
  try {
    const response = await api.get('/api/health');
    const health = response.data as Health;
    healthElement.innerHTML = `
      <span class="text-emerald-300">${escapeHtml(health.validation)}</span><br>
      <span>${escapeHtml(health.sourceOfTruth)}</span><br>
      <span>SHA ${escapeHtml(shortSha(health.sourceCommitSha))} · ${health.skillCount} skills</span>
    `;
  } catch {
    healthElement.innerHTML = '<span class="text-red-300">BACKEND UNKNOWN</span>';
  }
}

selfCheckButton.addEventListener('click', async () => {
  clearError();
  diagnosticElement.classList.add('hidden');
  selfCheckButton.disabled = true;
  selfCheckButton.textContent = 'Sprawdzam wszystkie endpointy…';
  try {
    const [skillsResponse, openApiResponse, postResolveResponse] = await Promise.all([
      api.get('/api/skills'),
      api.get('/api/openapi.json'),
      api.post('/api/resolve', { intent: 'Połącz ChatGPT z naszymi skillsami i backendem przez bezpieczny bridge' }),
    ]);
    const skills = skillsResponse.data as SkillListResult;
    const openApi = openApiResponse.data as OpenApiResult;
    const resolved = postResolveResponse.data as ResolveResult;
    const pathCount = Object.keys(openApi.paths ?? {}).length;
    const passed = skills.skills.length > 0
      && openApi.openapi === '3.1.0'
      && pathCount >= 4
      && resolved.selectedSkill.id === 'tools.capability-broker';
    if (!passed) throw new Error('Self-check nie spełnił kontraktu');
    diagnosticElement.innerHTML = `
      <strong class="text-emerald-200">API SELF-CHECK PASS</strong><br>
      <span>GET /api/skills: ${skills.skills.length} skills</span><br>
      <span>GET /api/openapi.json: ${escapeHtml(openApi.info.title)} v${escapeHtml(openApi.info.version)}, ${pathCount} paths</span><br>
      <span>POST /api/resolve: ${escapeHtml(resolved.selectedSkill.id)}</span><br>
      <span>source SHA: ${escapeHtml(shortSha(skills.evidence.sourceCommitSha))}</span>
    `;
    diagnosticElement.classList.remove('hidden');
  } catch {
    showError('Pełny self-check API nie przeszedł. Status pozostaje UNKNOWN.');
  } finally {
    selfCheckButton.disabled = false;
    selfCheckButton.textContent = 'Pełny self-check API';
  }
});

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  clearError();
  resultElement.classList.add('hidden');
  const intent = intentInput.value.trim();
  if (!intent) {
    showError('Wpisz intencję, aby router mógł wybrać skill.');
    intentInput.focus();
    return;
  }

  resolveButton.disabled = true;
  resolveButton.textContent = 'Rozstrzygam…';
  try {
    const resolvedResponse = await api.get(`/api/resolve?intent=${encodeURIComponent(intent)}`);
    const resolved = resolvedResponse.data as ResolveResult;
    const contractResponse = await api.get(`/api/skills/${encodeURIComponent(resolved.selectedSkill.id)}`);
    const contract = contractResponse.data as ContractResult;
    const tools = resolved.selectedSkill.tools.map((tool) => `<li>${escapeHtml(tool)}</li>`).join('');
    const matched = resolved.selectedSkill.matchedTerms.length
      ? resolved.selectedSkill.matchedTerms.map(escapeHtml).join(', ')
      : 'fallback bez dopasowania';

    resultElement.innerHTML = `
      <div class="mb-5 flex flex-col gap-3 border-b border-slate-800 pb-5 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <p class="font-mono text-xs uppercase tracking-[0.2em] text-emerald-300">Wybrany kontrakt</p>
          <h2 class="mt-2 break-all font-serif text-2xl font-bold text-amber-200 sm:text-3xl">${escapeHtml(resolved.selectedSkill.id)}</h2>
          <p class="mt-2 text-sm text-slate-400">Dopasowanie: ${matched}</p>
        </div>
        <div class="rounded-xl border border-slate-700 bg-slate-950 px-4 py-3 font-mono text-xs">
          <div>permission: <span class="text-amber-200">${escapeHtml(resolved.selectedSkill.permission)}</span></div>
          <div>score: ${resolved.selectedSkill.score}</div>
          <div>status: ${escapeHtml(resolved.status)}</div>
        </div>
      </div>
      <div class="grid gap-5 lg:grid-cols-[0.34fr_0.66fr]">
        <aside class="rounded-xl border border-slate-800 bg-slate-950/70 p-4">
          <h3 class="font-mono text-xs uppercase tracking-[0.2em] text-slate-400">Dozwolone narzędzia</h3>
          <ul class="mt-3 space-y-2 font-mono text-sm text-slate-300">${tools}</ul>
          <div class="mt-5 border-t border-slate-800 pt-4 font-mono text-xs text-slate-500">
            <p>commit ${escapeHtml(shortSha(resolved.evidence.sourceCommitSha))}</p>
            <p>registry ${escapeHtml(shortSha(resolved.evidence.registrySha256))}</p>
            <p>skill ${escapeHtml(shortSha(contract.contract.sha256))}</p>
          </div>
        </aside>
        <article class="min-w-0 rounded-xl border border-slate-800 bg-slate-950/70 p-4">
          <h3 class="mb-3 font-mono text-xs uppercase tracking-[0.2em] text-slate-400">SKILL.md</h3>
          <pre class="max-h-[34rem] overflow-auto whitespace-pre-wrap break-words font-mono text-xs leading-6 text-slate-300 sm:text-sm">${escapeHtml(contract.contract.content)}</pre>
        </article>
      </div>
    `;
    resultElement.classList.remove('hidden');
    resultElement.scrollIntoView({ behavior: 'smooth', block: 'start' });
  } catch {
    showError('Nie udało się pobrać zweryfikowanego kontraktu. Status pozostaje UNKNOWN.');
  } finally {
    resolveButton.disabled = false;
    resolveButton.textContent = 'Rozstrzygnij skill';
  }
});

void loadHealth();
