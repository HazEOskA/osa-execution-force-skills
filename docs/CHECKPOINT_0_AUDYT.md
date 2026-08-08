# Checkpoint 0 — audyt stanu początkowego

> Dokument historyczny control plane v1. Bieżący stan i drift definiuje
> `docs/ARCHITECTURE_LOCK_RUNTIME_V2.md`; poniższych braków ani nazw endpointów nie należy czytać jako
> opisu aktualnego runtime’u.

Data audytu: 2026-08-02  
Repozytorium: `HazEOskA/osa-execution-force-skills`  
Branch roboczy: `finish/osa-skills-80-of-80`  
Zdalny punkt startowy: `d27d2c1e953773cca200f647b06a759c3c69b789`

## Tożsamość i źródło prawdy

- Kanonicznym źródłem prawdy jest prywatne repozytorium GitHub `HazEOskA/osa-execution-force-skills`.
- Branch roboczy utworzono bezpośrednio z `main`.
- Porównanie GitHub przed pierwszą zmianą: `identical`, `ahead_by: 0`, `behind_by: 0`.
- Lokalny snapshot odtworzono z dokładnego zdalnego SHA. Wszystkie 16 lokalnych blobów ma SHA zgodne z GitHub.
- Repozytorium zawiera 19 commitów, 27 wpisów skillsów, 12 wpisów narzędzi i 16 plików źródłowych.

## Stan faktyczny

Aktualna implementacja jest minimalnym backendem FastAPI, a nie kompletną platformą dystrybucji skillsów. Zawiera:

- FastAPI i SQLAlchemy;
- YAML registry skillsów i narzędzi;
- rozstrzyganie uprawnień `GREEN / YELLOW / RED / BLACK`;
- Bearer API key z porównaniem w stałym czasie;
- HMAC approval związany z akcją, środowiskiem, SHA commita, hashem operacji i aktorem;
- single-use approval i ochronę przed replay;
- append-only Evidence w warstwie ORM oraz triggerze migracji SQLite;
- scorecard oparty na `VERIFIED + PASS`;
- typowane rekordy rollbacku bez wykonywania dowolnych poleceń shell;
- Dockerfile, Docker Compose i podstawowy GitHub Actions CI.

Nie istnieją jeszcze:

- przenośne katalogi `skills/<skill-id>/` z `SKILL.md` i `manifest.yaml`;
- wersjonowany schema manifestu;
- resolver zależności i wykrywanie cykli;
- deterministyczne pakowanie oraz checksum całego registry;
- endpointy dystrybucji skillsów, instalacji, aktualizacji i raportu tygodniowego;
- CLI `osa-skills` i adaptery runtime’ów;
- panel webowy;
- lock języka polskiego;
- PostgreSQL i Alembic;
- macierz 80 niezależnych testów akceptacyjnych;
- kompletny pipeline bezpieczeństwa, migracji, smoke i deploymentu.

## Wyniki walidacji bazowej

| Walidacja | Wynik | Dowód |
|---|---:|---|
| `python -m app.cli validate-registry` | PASS | `valid: true`, 27 skillsów, 12 narzędzi, 0 nieznanych referencji |
| `python -m compileall -q app tests` | PASS | kod wyjścia 0 |
| `python -m ruff check .` | FAIL | 16 błędów `E501` w `app/main.py` |
| `python -m ruff format --check .` | FAIL | 2 pliki wymagają formatowania |
| `python -m pytest -q` | PASS | 4 testy, 4 PASS |
| `python -m pytest --cov=app --cov-fail-under=95 -q` | FAIL | 83.29%, wymagane minimum 95% |
| `GET /health` przez `TestClient` | PASS | HTTP 200, `status: ok` |
| `GET /api/v1/scorecard` przez `TestClient` | PASS techniczny | HTTP 200, rzeczywisty wynik `0/80` |

## Kontrakt API

Istnieje 13 ścieżek OpenAPI:

- `/health`;
- `/api/v1/dashboard`;
- `/api/v1/registry/report`;
- `/api/v1/permissions/resolve`;
- `/api/v1/missions`;
- `/api/v1/missions/{mission_id}`;
- `/api/v1/evidence`;
- `/api/v1/scorecard`;
- `/api/v1/upgrade-gap`;
- `/api/v1/approvals`;
- `/api/v1/approvals/consume`;
- `/api/v1/rollbacks/plan`;
- `/api/v1/rollbacks/execute`.

Brakuje między innymi `auth/status`, katalogu i szczegółów skillsów, manifestów, wersji, downloadu, checksum, tools, install plan/verify, updates i weekly report.

## Scorecard

- `points`: 0
- `max_points`: 80
- 16 domen ma `score: 0` i status `UNVERIFIED_IN_CURRENT_DATASET`.
- Baza audytowa nie zawiera żadnego evidence.
- Nie wolno podnosić wyniku przez seedowanie ani zmianę progów.

## Cztery kontry techniczne

1. **Obecny kierunek nie może dostarczyć instalowalnych skillsów.** Registry przechowuje wyłącznie płaskie wpisy YAML, bez `SKILL.md`, manifestów, plików pakietu, zależności wersjonowanych i checksumów.
2. **Obecny kontrakt łamie twardy lock języka polskiego.** README, OpenAPI, komunikaty API, CLI, opisy registry i statusy operatora są po angielsku; brak testu blokującego regresję językową.
3. **Obecny scorecard nie dowodzi 80/80.** Baza startowa daje 0/80, brak 16 misji weryfikacyjnych i odtwarzalnych artefaktów, a istniejący algorytm przyjmuje najwyższy pojedynczy poziom zamiast pełnej sekwencji bram dowodowych.
4. **Obecny deployment nie spełnia kontraktu produkcyjnego.** Docker Compose wymusza SQLite, nie ma Alembic/PostgreSQL, panelu, smoke, skanu obrazu, testów bezpieczeństwa ani blokady coverage 95%.

## Priorytety naprawy

1. Checkpoint 1: wersjonowany manifest, walidator, zależności, checksum i deterministyczne pakowanie.
2. Checkpoint 2: backend dystrybucji zgodny z istniejącym API.
3. Checkpoint 3: instalator i adaptery runtime’ów.
4. Checkpoint 4: polski panel i automatyczny lock językowy.
5. Checkpointy 5–8: prawdziwe evidence, 80 testów, migracje, security, deployment i clean-room.

## Ryzyko wykonawcze

Misja jest większa niż pojedyncza poprawka: obejmuje backend, CLI, frontend, bazę, bezpieczeństwo, CI i dowody operacyjne. Checkpointy muszą pozostać odrębnymi, walidowanymi commitami. Niedopuszczalne jest uznanie samego wygenerowania kodu lub raportu za wynik 80/80.
