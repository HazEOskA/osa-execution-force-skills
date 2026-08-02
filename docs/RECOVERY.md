# Recovery

## Instalator

Instalacja jest atomowa. Poprzedni katalog trafia do `.osa-skills-backups`, a usunięty skill do `.osa-skills-trash`. Restore przyjmuje wyłącznie katalog bezpośrednio pod jednym z tych kontrolowanych rootów. Błąd w środku wielopakietowego planu cofa wcześniejsze operacje.

## Backend

Rollback jest rekordem typowanym i idempotentnym. Wykonanie wymaga approval z akcją `rollback.execute`, zgodnym środowiskiem, commit SHA, operation hash i aktorem. Backend nie uruchamia dowolnej komendy shell.

## Baza

Migracje są forward-only. Downgrade zgłasza błąd. Recovery polega na odtworzeniu backupu PostgreSQL do osobnej instancji, uruchomieniu `alembic upgrade head`, sprawdzeniu triggera append-only i dopiero wtedy przełączeniu ruchu.

Nie wolno usuwać ani modyfikować Evidence podczas recovery.

Walidacja clean-room potwierdziła restore instalacji z kontrolowanego kosza, ponowną instalację z cache offline oraz restart backendu na tej samej bazie. Nie zastępuje to backup/restore PostgreSQL w docelowym środowisku produkcyjnym.
