# Manifest skilla 1.0

Każdy katalog `skills/<skill-id>/` zawiera niepusty `SKILL.md` oraz `manifest.yaml` zgodny ze schematem Pydantic `ManifestSkilla`.

## Reguły kontraktu

- `id` jest stabilne i musi odpowiadać nazwie katalogu oraz wpisowi w registry.
- `wersja` używa SemVer, a `jezyk` ma wartość `pl-PL`.
- Dozwolone runtime’y to Codex, Claude Code, Cursor, OSA Runtime i standardowe CLI.
- Narzędzia i uprawnienie muszą odpowiadać kanonicznemu registry.
- Wszystkie zależności muszą istnieć; cykle są odrzucane.
- `rollback` i `testy_kontraktowe` nie mogą być puste.
- Dowiązania symboliczne oraz pliki spoza dozwolonej struktury są odrzucane.

## Checksum pakietu

SHA-256 jest liczony po wszystkich plikach w kolejności leksykograficznej. Do skrótu wchodzi ścieżka względna, bajty pliku i separator zerowy. W `manifest.yaml` wartość `checksum_pakietu` jest na czas liczenia kanonizowana do 64 zer. Dzięki temu checksum chroni cały manifest bez cyklicznej zależności od własnej wartości.

## Pakowanie

`python -m app.cli pakuj-skill <skill-id> <plik.zip>` buduje ZIP z:

- uporządkowaną listą plików;
- stałym timestampem `1980-01-01T00:00:00`;
- stałymi uprawnieniami plików;
- poziomem kompresji 9;
- końcowym SHA-256 archiwum.

Dwa uruchomienia na identycznym źródle muszą zwrócić identyczne bajty i SHA-256.
