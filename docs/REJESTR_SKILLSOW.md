# Rejestr skillsów

Kanoniczne pliki to `registry/skills.registry.yaml` oraz `registry/tools.registry.yaml`. Registry zawiera 27 skillsów i 12 narzędzi. Pakiet bez wpisu w registry albo wpis bez pakietu jest błędem.

Compiler sprawdza:

- unikalność ID;
- format ID i SemVer;
- locale `pl-PL`;
- znane narzędzia i zależności;
- brak cykli;
- zgodność uprawnienia i narzędzi z registry;
- konflikt operacji zabronionych z rollbackiem;
- dozwolone pliki i zakaz symlinków;
- checksum każdego pakietu.

Walidacja:

```bash
python -m app.cli validate-registry
python -m app.cli raport-registry
```

Aktualny checksum registry jest wyliczany deterministycznie. Czas wygenerowania nie wchodzi do checksumu.
