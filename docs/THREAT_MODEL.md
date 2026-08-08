# Model zagrożeń

## Chronione aktywa

- sekrety API i approval;
- integralność skillsów i registry;
- niezmienność Evidence;
- środowisko wykonawcze operatora;
- dane PostgreSQL;
- historia Git i artefakty release.

## Główne scenariusze

| Zagrożenie | Kontrola | Ryzyko pozostałe |
|---|---|---|
| kradzież klucza Bearer | env-only, brak logowania nagłówka, redakcja | rotacja leży po stronie operatora |
| replay approval | nonce/ID, expiry, binding, single-use | kompromitacja sekretu HMAC wymaga rotacji |
| złośliwy ZIP | checksum, ZIP slip, symlink i allowlista plików | skrypty z pakietu nie są automatycznie wykonywane |
| manipulacja Evidence | brak API mutacji, event ORM, trigger DB, authority nadawane przez Engine | administrator DB pozostaje granicą zaufania |
| fałszywy rollback | `/execute` fail-closed, `/authorize` nie deklaruje wykonania | typed executor produkcyjny pozostaje niezaimplementowany |
| fałszywa kompatybilność runtime | jawny poziom `FILESYSTEM_PACKAGE_INSTALLATION` | behavioral integration hostów pozostaje `UNKNOWN` |
| path traversal | walidacja ID i resolve parent | nowe adaptery muszą zachować kontrakt |
| DoS | limit rozmiaru i limiter procesowy | wiele replik wymaga wspólnego limitera |
| supply chain obrazu | przypięte główne wersje akcji, Trivy | wynik bieżącego skanu jest UNKNOWN bez runu CI |
| błędna produkcja | PostgreSQL i sekrety wymagane fail-closed | konfiguracja proxy i TLS jest zewnętrzna |

## Operacje zabronione

BLACK nie może zostać zatwierdzone approvalem. API rollbacku nie wykonuje shell ani nie zapisuje `COMPLETED`; może wyłącznie autoryzować plan. Instalator nie uruchamia kodu z pobranego skilla. Evidence i execution events v2 nie podlegają UPDATE ani DELETE.
