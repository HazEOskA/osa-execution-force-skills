# Połączenie ChatGPT / MCP z OSA Execution Force

## Status zakresu

Ten moduł jest pierwszą, bezpieczną warstwą połączenia. Udostępnia wyłącznie odczyt kanonicznego registry:

- `osa_status`
- `osa_list_skills`
- `osa_get_skill`
- `osa_registry_report`

Nie udostępnia `osa_execute`, nie wykonuje skilli i nie zmienia stanu. Brak wykonawcy potwierdzonego dowodami pozostaje `UNKNOWN`.

## Source of Truth

Jedynym źródłem prawdy jest repozytorium `HazEOskA/osa-execution-force-skills`. MCP nie przechowuje kopii definicji skilli. Przy deploymentcie ustaw `OSA_SOURCE_COMMIT_SHA` na dokładny SHA wdrażanego commita.

## Kontrakt SDK

Bridge jest przypięty do stabilnej linii `mcp>=2.0.0,<3`. Używa `MCPServer`, Streamable HTTP oraz typów z aliasu `mcp.types`. Zmiana głównej wersji SDK wymaga osobnego PR, ponownego testu deskryptorów narzędzi i smoke testu transportu.

## Uruchomienie lokalne

```powershell
Set-Location D:\OsaTechGPT\repos\osa-execution-force-skills
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
$env:OSA_ACTIONS_API_KEY = "<długi-losowy-sekret>"
$env:OSA_SOURCE_COMMIT_SHA = (git rev-parse HEAD)
.\.venv\Scripts\python.exe -m app.mcp_start
```

Endpoint MCP:

```text
http://127.0.0.1:8644/mcp
```

Transport: Streamable HTTP, stateless, JSON responses.

## Uwierzytelnienie

Każde żądanie MCP wymaga:

```http
Authorization: Bearer <OSA_ACTIONS_API_KEY>
```

Brak skonfigurowanego sekretu daje `503`. Brak lub niepoprawny token daje `401`. Porównanie tokenu jest wykonywane w stałym czasie.

## Test klientem MCP

MCP Inspector lub inny klient musi przekazać nagłówek Bearer. Dodatkowo można użyć OpenAI Responses API z remote MCP, ponieważ konfiguracja narzędzia MCP obsługuje własne nagłówki HTTP.

Przykładowy cel:

```text
https://skills.osatechgpt.dev/mcp
```

## Nginx

Proces MCP domyślnie nasłuchuje wyłącznie na `127.0.0.1:8644`. Publiczny ruch powinien przechodzić przez HTTPS i Nginx.

```nginx
location /mcp {
    proxy_pass http://127.0.0.1:8644/mcp;
    proxy_http_version 1.1;
    proxy_set_header Host 127.0.0.1:8644;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_buffering off;
    proxy_read_timeout 300s;
}
```

Jeżeli Nginx zachowuje publiczny nagłówek `Host`, ustaw jawnie:

```text
OSA_MCP_ALLOWED_HOSTS=skills.osatechgpt.dev,skills.osatechgpt.dev:*
OSA_MCP_ALLOWED_ORIGINS=https://skills.osatechgpt.dev
OSA_MCP_EXPECTED_HOST=skills.osatechgpt.dev
```

## ChatGPT Developer Mode

Stan produktu należy weryfikować przed wdrożeniem. Według dokumentacji OpenAI z 5 sierpnia 2026:

- niestandardowe aplikacje MCP działają w ChatGPT web, nie w aplikacji mobilnej;
- Pro może podłączać własne MCP w trybie read/fetch;
- pełne write/modify MCP jest dostępne dla Business, Enterprise i Edu;
- plan Plus nie jest wymieniony jako plan obsługujący własne MCP.

Oficjalna dokumentacja:

- https://help.openai.com/en/articles/12584461-developer-mode-and-full-mcp-connectors-in-chatgpt-beta
- https://help.openai.com/en/articles/12515353-build-with-the-apps-sdk

Aktualny most używa statycznego Bearer tokenu. Klient MCP musi umieć przekazać własny nagłówek `Authorization`. Jeżeli konfiguracja aplikacji ChatGPT nie udostępnia statycznych nagłówków, produkcyjne podłączenie wymaga OAuth albo Secure MCP Tunnel. Nie wolno publikować endpointu bez uwierzytelnienia.

## Walidacja

```powershell
.\.venv\Scripts\python.exe -m ruff check app/mcp_server.py app/mcp_start.py tests/test_mcp_bridge.py
.\.venv\Scripts\python.exe -m mypy app
.\.venv\Scripts\python.exe -m pytest -q
```

Minimalny smoke test:

1. bez `OSA_ACTIONS_API_KEY` endpoint odrzuca ruch;
2. bez Bearer tokenu endpoint zwraca `401`;
3. klient widzi dokładnie cztery narzędzia read-only;
4. `osa_status` zwraca repozytorium SoT oraz `OSA_SOURCE_COMMIT_SHA`;
5. żadne narzędzie nie ma możliwości mutacji ani wykonania skilla.

## Następna bramka

`osa_execute` może zostać dodane dopiero po wskazaniu i zweryfikowaniu rzeczywistego executora/capability brokera. Kontrakt musi obejmować permission resolver, approval, idempotency, trace ID, execution ID oraz append-only evidence.
