# Adaptery runtime’ów

Wspierane adaptery:

- `CodexAdapter`;
- `ClaudeCodeAdapter`;
- `CursorAdapter`;
- `OsaRuntimeAdapter`;
- `GenericFilesystemAdapter` dla standardowego CLI.

Każdy adapter realizuje ten sam kontrakt:

1. wykrycie środowiska;
2. wyznaczenie bezpiecznej ścieżki skilla;
3. instalacja bez utraty treści pakietu;
4. weryfikacja `SKILL.md`, `manifest.yaml` i checksumu;
5. lista plików należących do instalacji;
6. atomowa aktualizacja z backupem;
7. odzyskiwalne odinstalowanie;
8. przywrócenie wyłącznie z kontrolowanego backupu lub kosza.

Domyślne katalogi są wyznaczane względem katalogu użytkownika albo standardowej zmiennej runtime’u. Żadna ścieżka konkretnego komputera nie jest zaszyta w kodzie. Jawny `--katalog` zawsze ma pierwszeństwo.

Adapter odrzuca ID zawierające traversal. Backup może zostać przywrócony tylko wtedy, gdy należy do kontrolowanego katalogu adaptera i nie nadpisuje istniejącej instalacji.
