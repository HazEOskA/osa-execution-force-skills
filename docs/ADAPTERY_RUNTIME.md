# Adaptery instalacji pakietów runtime’ów

Wspierane adaptery:

- `CodexAdapter`;
- `ClaudeCodeAdapter`;
- `CursorAdapter`;
- `OsaRuntimeAdapter`;
- `GenericFilesystemAdapter` dla standardowego CLI.

Każdy adapter realizuje ten sam kontrakt `FILESYSTEM_PACKAGE_INSTALLATION`:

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

Każdy raport adaptera zawiera `integration_level=FILESYSTEM_PACKAGE_INSTALLATION` oraz `behavioral_integration_verified=false`. PASS oznacza integralną operację na pakiecie, nie poprawne wstrzyknięcie intencji, respektowanie tool policy, wykonanie przejść ani evidence w hoście.

Status `VERIFIED_BEHAVIORAL_INTEGRATION` wymaga osobnego testu end-to-end uruchomionego we właściwym Codex, Claude Code, Cursor, OSA Runtime albo CLI. Takiego dowodu repo obecnie nie zawiera, więc kompatybilność behawioralna wszystkich pięciu hostów jest `UNKNOWN`.
