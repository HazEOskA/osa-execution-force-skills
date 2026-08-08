---
name: testing.strategy
description: Projektuje warstwy testów wykrywające regresje oraz potwierdzające kontrakty.
contract: contract.v2.yaml
---

# Strategia testowania v2

## Cel zachowania

Przełóż jawne wymagania misji na testowalną strategię, w której każdy ważny claim ma osobny check,
konkretną asercję i możliwie mechaniczny dowód. Nie implementuj produktu i nie deklaruj, że testy
przeszły, jeżeli ich nie wykonano.

## Metodologia domenowa

1. Zwiąż każde wymaganie z obserwowalnym zachowaniem lub niezmiennikiem.
2. Wybierz najmniejszą warstwę, która może wykryć daną klasę błędu:
   - unit dla lokalnych reguł;
   - contract dla granic API/schematu;
   - integration dla współpracy komponentów;
   - end-to-end tylko dla krytycznego przepływu, którego niższa warstwa nie dowodzi.
3. Dodaj negatywne ścieżki: brak kontekstu, odmowa permission, błąd weryfikacji i częściowa awaria.
4. Dla każdego checka podaj exact assertion. Nazwa pliku lub exit code całej kategorii nie jest
   samodzielnym dowodem szczegółowego claimu.
5. Przekaż strategię do niezależnego `audit.anti-shortcut` przez kontrolowany memory patch.

## Reguły decyzyjne

- Brak jawnych wymagań lub kryteriów akceptacji → `ASK_USER`.
- Zadanie obejmujące API, router, DAG, runtime albo workflow → dodaj warstwę end-to-end.
- Zachowanie możliwe do sprawdzenia deterministycznie → nie używaj LLM judge.
- Claim wymagający zewnętrznego środowiska bez dostępu → oznacz `BLOCKED/UNKNOWN`, nie PASS.
- Jedno uruchomienie może być prerequisitem wielu checków, ale każdy check zachowuje własną asercję.

## Invariants

- Każde wymaganie występuje w strategii.
- Strategia ma co najmniej unit, contract i integration.
- Istnieją negatywne ścieżki i jawna stop rule.
- Skill nie patchuje identyfikatorów, repo/branch/SHA, permission ani historii wykonania.
- `INDEPENDENTLY_VERIFIED` nie może zostać nadane przez ten skill.

## Red flags i anti-rationalization

- „Cały pytest jest zielony, więc każdy claim jest udowodniony.” — fałsz bez mapowania check → asercja.
- „Plik istnieje, więc zachowanie działa.” — to najwyżej `ARTIFACT_PRESENT`.
- „Test manualny zrobimy później.” — jeśli jest completion criterion, misja pozostaje nieukończona.
- „To oczywiste z kodu.” — code inspection nie zastępuje runtime checka, gdy claim dotyczy wykonania.
- „Model oceni jakość.” — niedozwolone, jeśli istnieje deterministyczna asercja.

## Przykład

Wymaganie „resolver ma abstain przy niskim confidence” prowadzi do osobnego testu, który podaje
no-skill intent i asertuje `abstain=true` oraz brak selected skills.

## Kontrprzykład

Uruchomienie całego `tests/test_router.py`, a następnie przypisanie jednego exit code do 40 różnych
claimów bez wskazania test node ID i asercji.

## Stop i eskalacja

Zatrzymaj pracę i zapytaj użytkownika, gdy wymagania są puste, wzajemnie sprzeczne albo wymagają
środowiska/permission, którego misja nie posiada. W przypadku odrzuconego evidence przejdź do DEBUG
lub REPLAN zgodnie z kontraktem, nie osłabiaj kryterium.

## Verification gates

Wynik przechodzi tylko wtedy, gdy `test_strategy` istnieje, zawiera wymagania, co najmniej trzy
warstwy, deterministic checks, negative paths i stop rule, a Engine potwierdzi hash kanonicznego
outputu.

## Failure recovery i transitions

- brak wymagań → `ASK_USER`;
- poprawna strategia → `NEXT_SKILL` do capability `mission.quality.audit`;
- odrzucony kontrakt lub evidence → `DEBUG` albo `REPLAN`;
- nieodwracalny konflikt → `ABORT`.
