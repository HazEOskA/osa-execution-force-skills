---
name: product.execution-design
description: Przekłada cel produktu na użyteczny, mierzalny i testowalny przepływ.
---

# Projektowanie wykonania produktu

## Cel

Przekłada cel produktu na użyteczny, mierzalny i testowalny przepływ.

## Procedura

1. Potwierdź repozytorium, branch, HEAD, zakres oraz stan chroniony.
2. Sprawdź wymagane narzędzia i efektywne uprawnienie przed działaniem.
3. Wykonaj najmniejszą zmianę zgodną z aktywnym kontraktem.
4. Uruchom testy kontraktowe i zbierz odtwarzalny dowód.
5. W przypadku błędu zastosuj zdefiniowany rollback i zapisz wynik.

## Zasady dowodowe

- Nie deklaruj sukcesu bez wyniku komendy, artefaktu albo potwierdzonego SHA.
- Stan niepotwierdzony oznacz jako `UNKNOWN`.
- Nie wykonuj operacji wymienionych w `zabronione`.

## Wynik

Zwróć polski raport walidacji z wynikiem, dowodami, ryzykiem i rollbackiem.

