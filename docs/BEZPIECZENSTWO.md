# Bezpieczeństwo

## Aktywne kontrole

- Bearer API key i porównanie w stałym czasie;
- HMAC approval, binding, expiry, single-use i replay rejection;
- rate limiting na proces;
- jawny CORS bez wildcard;
- CSP, `nosniff`, `DENY`, no-referrer i Permissions-Policy;
- limit `Content-Length`;
- correlation ID i strukturalne logi bez nagłówków autoryzacji;
- redakcja typowych sekretów oraz log injection;
- path traversal, symlink i ZIP slip protection;
- weryfikacja checksum;
- Evidence append-only;
- brak arbitrary shell w API i brak wykonywania skryptów skilla;
- walidacja konfiguracji production w trybie fail-closed.

Limiter jest lokalny dla procesu. Wdrożenie wieloreplikowe powinno zastąpić go współdzielonym limiterem na reverse proxy lub storage. To jawne ograniczenie, nie ukryta gwarancja.

Skan obrazu w CI używa Trivy i blokuje naprawialne podatności HIGH/CRITICAL. Wynik skanu dla aktualnego commita pozostaje `UNKNOWN`, dopóki nie jest dostępny artefakt workflow.
