# Architektura

OSA Execution Force Skills jest jednym repozytorium źródłowym dla registry, pakietów skillsów, API, instalatora, panelu, polityk, migracji i raportów. Nie ma drugiego snapshotu będącego źródłem prawdy.

## Warstwy

1. `registry/` opisuje stabilne ID skillsów i narzędzi.
2. `skills/` zawiera 27 przenośnych pakietów z manifestami i checksumami.
3. `app/registry_compiler.py` waliduje graf, integralność i buduje deterministyczne ZIP-y.
4. `app/distribution.py` wystawia plan instalacji, verify oraz aktualizacje.
5. `app/installer.py` i `app/adapters.py` realizują bezpieczne operacje lokalne.
6. `app/main.py` udostępnia API sterujące, Evidence Ledger, scorecard, approvale i rollbacki.
7. `app/web/` jest polskim panelem korzystającym wyłącznie z prawdziwego API.
8. Alembic zarządza schematem SQLite w development i PostgreSQL w production.

## Granice zaufania

- wszystkie endpointy `/api/v1` wymagają Bearer API key;
- approval HMAC jest jednorazowy i związany z operacją;
- Evidence jest append-only w ORM i bazie;
- instalator nie wykonuje skryptów pobranych ze skilla;
- produkcja nie startuje z SQLite ani sekretami przykładowymi;
- wejścia plikowe są ograniczone do jawnych katalogów i formatów.

## Przepływ dystrybucji

Registry jest kompilowane przed startem. Backend publikuje manifest i archiwum. Instalator weryfikuje SHA-256, rozpakowuje do katalogu tymczasowego, sprawdza kontrakt, a następnie atomowo podmienia katalog. Poprzednia wersja trafia do kontrolowanego backupu.

## Trwałość

Production używa PostgreSQL i migracji `alembic upgrade head`. SQLite jest dopuszczone dla developmentu i testów. Kontener uruchamia migracje przed Uvicornem przez `python -m app.start`.
