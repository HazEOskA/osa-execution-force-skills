# Architektura

OSA Execution Force Skills jest jednym repozytorium źródłowym dla registry, pakietów skillsów, API, instalatora, panelu, polityk, migracji i raportów. Nie ma drugiego snapshotu będącego źródłem prawdy.

## Warstwy

1. `registry/` opisuje stabilne ID skillsów, narzędzi i hierarchiczne capabilities.
2. `skills/` zawiera 31 przenośnych pakietów z manifestami, checksumami i natywnym `contract.v2.yaml`; cztery pakiety GOD LAYER P0 mają deterministyczne backing executory współdzielone z RuntimeV2.
3. `app/registry_compiler.py` waliduje graf, integralność i buduje deterministyczne ZIP-y.
4. `app/distribution.py` wystawia plan instalacji, verify oraz aktualizacje.
5. `app/installer.py` i `app/adapters.py` realizują bezpieczne operacje lokalne.
6. `app/runtime_v2/` implementuje SkillContractV2, MissionContext, resolver, kompilator DAG, state machine, evidence verifier i behavioral eval harness.
7. `app/main.py` udostępnia kompatybilne `/api/v1` oraz wykonawcze `/api/v2`.
8. `app/web/` jest polskim panelem korzystającym wyłącznie z prawdziwego API.
9. Alembic zarządza schematem SQLite w development i PostgreSQL w production.

## Granice zaufania

- wszystkie endpointy `/api/v1` wymagają Bearer API key;
- approval HMAC jest jednorazowy i związany z operacją;
- Evidence jest append-only w ORM i bazie;
- caller nie może promować evidence do `INDEPENDENTLY_VERIFIED`;
- skill może zmienić pamięć tylko przez walidowany `MissionMemoryPatch`;
- instalator nie wykonuje skryptów pobranych ze skilla;
- produkcja nie startuje z SQLite ani sekretami przykładowymi;
- wejścia plikowe są ograniczone do jawnych katalogów i formatów.

## Przepływ dystrybucji

Registry jest kompilowane przed startem. Backend publikuje manifest i archiwum. Instalator weryfikuje SHA-256, rozpakowuje do katalogu tymczasowego, sprawdza kontrakt, a następnie atomowo podmienia katalog. Poprzednia wersja trafia do kontrolowanego backupu.

## Przepływ wykonawczy v2

Natural-language intent trafia do resolvera. Wybrane capabilities są kompilowane do DAG razem z dependencies, companions, precedence, conflicts, permissions i evidence gates. `RuntimeV2` wykonuje węzły, waliduje `SkillResult`, evidence i memory patch, zapisuje hash-chain event, rozwiązuje transition, a completion dopuszcza wyłącznie po przejściu criteria. Caller nie przekazuje `skill_ids` i nie steruje kolejnym węzłem.

## Trwałość

Production używa PostgreSQL i migracji `alembic upgrade head`. SQLite jest dopuszczone dla developmentu i testów. Kontener uruchamia migracje przed Uvicornem przez `python -m app.start`.
