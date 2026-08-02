# Panel operatora

Panel jest serwowany przez FastAPI pod `/panel`. Pliki HTML, CSS i JavaScript są częścią pakietu Python oraz obrazu Docker. Interfejs nie ma własnego źródła danych — każdy ekran pobiera aktualny stan z `/api/v1`.

## Uwierzytelnienie

Operator wprowadza Bearer API key w formularzu połączenia. Klucz trafia wyłącznie do `sessionStorage`, dzięki czemu znika po zamknięciu karty i nie jest zapisany w trwałym storage przeglądarki. Panel nie wyświetla ani nie loguje sekretu.

## Ekrany

- Przegląd systemu;
- Skillsy;
- Szczegóły skilla;
- Narzędzia;
- Instalacje — generuje rzeczywisty plan instalacji;
- Aktualizacje;
- Misje;
- Dowody;
- Scorecard 80/80;
- Luka rozwojowa;
- Approvale;
- Rollbacki;
- Bezpieczeństwo;
- Raport tygodniowy;
- Stan backendu.

Puste zbiory pokazują jawny stan „Brak danych do wyświetlenia”. Panel nie tworzy demonstracyjnych rekordów i nie seeduje scorecardu.

## Bezpieczne odpowiedzi

Lista approvali nie zwraca tokenów ani hashy operacji. Lista rollbacków nie zwraca pola `target`, ponieważ mogłoby zawierać fizyczną ścieżkę. Stan bezpieczeństwa zwraca wyłącznie aktywne kontrole i publiczne podsumowanie polityki, bez wartości sekretów.

## Walidacja

`tests/test_polish_language_lock.py` blokuje:

- brak wymaganych polskich ekranów;
- powrót znanych angielskich komunikatów operatora;
- angielskie nagłówki pomocy CLI;
- angielskie summary i opisy odpowiedzi OpenAPI.

Składnia JavaScript jest sprawdzana przez `node --check app/web/panel.js`. Smoke Uvicorn potwierdza `/panel`, `/health`, `/api/v1/auth/status` i `/api/v1/weekly-report` przez prawdziwe żądania HTTP.
