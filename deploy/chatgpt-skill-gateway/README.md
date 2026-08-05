# OSA ChatGPT Skill Gateway

Publiczny, tylko-do-odczytu gateway do używania kanonicznych skillsów OSA Execution Force przez ChatGPT/GPT Actions oraz interfejs operatora.

## Production

- aplikacja: `https://4dbddfe9bdfb86cfbe.v2.appdeploy.ai/`
- OpenAPI dla GPT Action: `https://4dbddfe9bdfb86cfbe.v2.appdeploy.ai/api/openapi.json`
- AppDeploy app ID: `4dbddfe9bdfb86cfbe`
- E2E: `6/6 PASS`
- publiczne endpointy: `6/6 COVERED` (`100%`)
- frontend errors: `0`
- backend errors: `0`
- QA run group: `3e992cd5f2832fdb`

## Source of Truth

Gateway nie przechowuje kopii skillsów. Przy każdym wywołaniu:

1. pobiera aktualny commit `main` z `HazEOskA/osa-execution-force-skills`;
2. pobiera `registry/skills.registry.yaml` z dokładnego SHA;
3. wybiera wyłącznie ID obecne w registry;
4. pobiera `SKILL.md` i `manifest.yaml` z tego samego SHA;
5. zwraca SHA commita oraz SHA-256 registry, kontraktu i manifestu.

## Zakres

- `GET /api/health`
- `GET /api/skills`
- `GET|POST /api/resolve`
- `GET /api/skills/{skillId}`
- `GET /api/openapi.json`

Gateway nie wykonuje skilli, nie zapisuje evidence i nie zmienia stanu. Warstwa wykonawcza pozostaje `UNKNOWN` do czasu potwierdzenia prawdziwego capability brokera.

## Mapowanie deploymentu AppDeploy

Pliki w tym katalogu są kanoniczną zawartością źródłową deploymentu:

- `backend/index.ts` -> runtime `backend/osa-gateway.ts`;
- runtime `backend/index.ts` jedynie re-eksportuje `handler` z `./osa-gateway`;
- `src/main.ts` -> runtime `src/main.ts`;
- `src/styles.css` -> runtime `src/styles.css`;
- `tests/tests.txt` -> runtime `tests/tests.txt`.

Runtime używa szablonu `html-static` z aplikacją `frontend+backend`. `package.json` dodaje zależność `yaml`. `index.html` ustawia tytuł `OSA Execution Force Skill Gateway` i pusty kontener `#app`.

## Polityka routingu

Router jest deterministyczny. Punktuje:

- pełne i częściowe dopasowanie ID skilla;
- wersjonowane aliasy w `INTENT_ALIASES`;
- tokeny nazw dozwolonych narzędzi.

Próg rozstrzygnięcia wynosi 5. Wynik poniżej progu zwraca `god-layer.mission-command` ze statusem `FALLBACK_UNKNOWN`. Router nie może zwrócić ID spoza aktualnego registry.

## GPT Action

Importuj schemat z:

```text
https://4dbddfe9bdfb86cfbe.v2.appdeploy.ai/api/openapi.json
```

Instrukcja GPT musi wymuszać sekwencję:

1. `resolveOsaSkill` dla intencji użytkownika;
2. `getOsaSkillContract` dla wybranego ID;
3. wykonanie procedury z pobranego `SKILL.md` przy użyciu dostępnych narzędzi;
4. raport: Root Cause, Files Changed, Implementation Summary, Validation Results, Remaining Risks, Rollback, Next Smallest Task.

Brak dowodu oznacza `UNKNOWN`.

## Rollback

AppDeploy utrzymuje wersjonowane snapshoty. Rollback deploymentu nie zmienia `main` repozytorium ani kanonicznych pakietów skillsów. Branch i PR pozostają oddzielone od produkcyjnego runtime do czasu jawnego merge.
