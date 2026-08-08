# Checkpoint 1 — kontrakty, registry i pakowanie

> Dokument historyczny control plane v1. Aktualny kontrakt wykonawczy znajduje się w
> `docs/ARCHITECTURE_LOCK_RUNTIME_V2.md`.

Data walidacji: 2026-08-02  
Branch: `finish/osa-skills-80-of-80`  
Punkt bazowy checkpointu: `2998c203fa277bd78831439946ca6039368b3a91`

## Zakres

- wersjonowany schema manifestu `1.0` oparty na Pydantic;
- 27 rzeczywistych pakietów odpowiadających 27 istniejącym ID registry;
- walidacja ID, SemVer, locale, runtime’u, uprawnień i wymaganych pól;
- walidacja wymaganych plików oraz dozwolonej struktury pakietu;
- walidacja nieznanych narzędzi, nieznanych zależności i cykli;
- walidacja konfliktu operacji zabronionych z rollbackiem;
- deterministyczny checksum każdego pakietu i całego registry;
- deterministyczne pakowanie ZIP bez zależności od czasu i katalogu tymczasowego;
- polski raport CLI i dokumentacja manifestu.

## Wynik registry

- `liczba_skillsow`: 27
- `liczba_narzedzi`: 12
- `aktywne_skillsy`: 27
- `wycofywane_skillsy`: 0
- `nieznane_referencje`: 0
- `konflikty`: 0
- `checksum_registry`: `7995c5a8efbc50797dafb85f9308fea06268adf42e02cb26ed050b755318b9c2`

## Walidacja

| Komenda | Wynik |
|---|---:|
| `python -m app.cli validate-registry` | PASS |
| `python -m compileall -q app tests` | PASS |
| `python -m ruff check .` | PASS |
| `python -m ruff format --check .` | PASS |
| `python -m pytest tests/test_registry_compiler.py -q` | 14 PASS |
| `python -m pytest -q` | 18 PASS |
| dwukrotne `python -m app.cli pakuj-skill backend.platform-engineering` | PASS |
| porównanie obu ZIP przez `cmp` | PASS |
| `python -m pytest --cov=app --cov-fail-under=95 -q` | FAIL: 84.02% |

Oba archiwa testowe miały 1551 bajtów oraz identyczny SHA-256:

`893bce790ee196e6a0756408366ae9b8c6ac9214f850a719a3c068f1fc3d7816`

## Pozostały gap

Checkpoint 1 nie zamyka całej misji. Globalny próg coverage 95% pozostaje niespełniony i musi zostać domknięty wraz z testami backendu w następnych checkpointach. Nie istnieją jeszcze endpointy dystrybucji, instalator, adaptery, panel, PostgreSQL/Alembic ani macierz 80 testów.

## Rollback

Rollback checkpointu polega na przywróceniu brancha do commita `2998c203fa277bd78831439946ca6039368b3a91`. `main` nie został zmodyfikowany.
