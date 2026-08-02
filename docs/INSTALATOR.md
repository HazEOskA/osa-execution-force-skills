# Instalator `osa-skills`

Instalator pobiera zweryfikowane pakiety z backendu, sprawdza SHA-256, rozpakowuje ZIP w izolowanym stagingu i przekazuje gotowy katalog do adaptera runtime’u.

## Konfiguracja

Sekrety nie są przyjmowane jako argumenty CLI. Ustaw:

- `OSA_SKILLS_API_KEY` — Bearer API key backendu;
- `OSA_SKILLS_API_URL` — adres backendu, domyślnie `http://127.0.0.1:8643`;
- opcjonalnie `OSA_SKILLS_CACHE_DIR` — katalog cache offline.

Runtime można wskazać przez `--runtime`. Dla `cli` wymagany jest jawny `--katalog`. Bez `--runtime` instalator kontynuuje tylko wtedy, gdy wykryje dokładnie jeden runtime.

## Komendy

```text
osa-skills lista
osa-skills szukaj <fraza>
osa-skills pokaz <skill-id>
osa-skills zainstaluj <skill-id>
osa-skills aktualizuj <skill-id>
osa-skills aktualizuj-wszystkie
osa-skills usun <skill-id>
osa-skills sprawdz <skill-id>
osa-skills diagnoza
osa-skills synchronizuj
osa-skills wersja
```

Instalacja i aktualizacja wspierają `--dry-run`, `--offline`, `--wersja` oraz `--zgoda-na-nadpisanie`.

## Bezpieczeństwo instalacji

- limit archiwum: 10 MiB;
- limit po rozpakowaniu: 50 MiB;
- limit plików: 500;
- odrzucenie ścieżek absolutnych, `..`, backslashy i symlinków;
- zapis plików przez tryb wyłącznego utworzenia;
- porównanie SHA-256 pobranego ZIP;
- porównanie ID, wersji i checksumu pakietu z planem;
- staging na tym samym filesystemie co runtime;
- atomowe przeniesienie katalogu docelowego;
- automatyczne odtworzenie poprzedniej instalacji po błędzie;
- brak wykonywania skryptów z pakietu.

## Lockfile

`osa-skills.lock.json` przechowuje dla każdej instalacji:

- skill ID i wersję;
- checksum pakietu;
- czas instalacji i źródło;
- runtime oraz ścieżkę instalacji;
- zależności;
- wynik walidacji;
- dokładną listę plików należących do pakietu.

Ręczne zmiany blokują aktualizację lub usunięcie. Operator może świadomie zezwolić na zastąpienie przez `--zgoda-na-nadpisanie`.

## Cache offline

Po poprawnym pobraniu instalator atomowo zapisuje ZIP i metadane w cache. Tryb `--offline` rozwiązuje zależności wyłącznie z lokalnych, zweryfikowanych wpisów cache. Uszkodzony SHA cache blokuje instalację.

## Usunięcie i recovery

`usun` nie kasuje pakietu bezpowrotnie. Adapter przenosi go do kontrolowanego `.osa-skills-trash` i zwraca ścieżkę recovery. Aktualizacja przechowuje poprzednią wersję w `.osa-skills-backups`.
