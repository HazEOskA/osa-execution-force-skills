# Backend API dystrybucji skillsów

Backend zachowuje istniejące endpointy misji, evidence, scorecardu, approval i rollbacku oraz udostępnia bezpieczne kontrakty dystrybucji pod `/api/v1`.

## Uwierzytelnienie

Poza `/health` i `/openapi.json` endpointy wymagają nagłówka `Authorization: Bearer <klucz>`. Klucz jest porównywany w stałym czasie. `GET /api/v1/auth/status` potwierdza aktora bez ujawniania sekretu.

## Katalog

- `GET /api/v1/registry/report` — deterministyczny raport registry;
- `GET /api/v1/skills` — lista skillsów bez fizycznych ścieżek serwera;
- `GET /api/v1/skills/{skill_id}` — szczegóły skilla;
- `GET /api/v1/skills/{skill_id}/manifest` — pełny publiczny manifest;
- `GET /api/v1/skills/{skill_id}/versions` — dostępne wersje;
- `GET /api/v1/skills/{skill_id}/checksum` — checksum źródła pakietu i archiwum;
- `GET /api/v1/tools` — kanoniczna lista narzędzi.

## Download

`GET /api/v1/skills/{skill_id}/download` buduje ZIP w pamięci. Nazwa pliku pochodzi wyłącznie ze zweryfikowanego ID. Odpowiedź zawiera `X-Package-SHA256` i `ETag`. Backend nie zwraca katalogów tymczasowych ani fizycznych ścieżek.

## Instalacja i aktualizacje

- `POST /api/v1/install/plan` rozwiązuje zależności w kolejności topologicznej, sprawdza runtime i wskazuje, czy wymagany jest approval;
- `POST /api/v1/install/verify` porównuje runtime, SemVer i checksum pakietu;
- `GET /api/v1/updates` zwraca katalog najnowszych wersji albo porównuje konkretną instalację.

Endpoint planowania nie zapisuje plików i nie wykonuje skryptów ze skilla. Faktyczną instalację wykona lokalny instalator z adapterem runtime’u w Checkpoincie 3.

## Błędy

- `400` — niepoprawna wersja, runtime lub kontrakt operacji;
- `401` — brak albo błędny Bearer API key;
- `404` — nieznany skill;
- `422` — dane wejściowe odrzucone przez schema;
- `500` — niespójne registry albo błąd deterministycznego pakowania.
