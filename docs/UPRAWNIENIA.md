# Uprawnienia

Poziomy mają porządek `GREEN < YELLOW < RED < BLACK`. Efektywny poziom jest maksimum z poziomu skilla, narzędzia, środowiska, akcji i wrażliwości danych.

| Poziom | Znaczenie |
|---|---|
| GREEN | operacja autonomiczna |
| YELLOW | operacja rejestrowana i chroniona bramką |
| RED | wymagany jawny approval operatora |
| BLACK | twarda odmowa bez możliwości obejścia |

Approval zawiera akcję, środowisko, commit SHA, hash operacji, aktora, czas ważności i losowe ID. Podpis HMAC jest porównywany w stałym czasie. Token jest single-use; replay, zły podpis, expiry lub zmiana bindingu kończą się odmową.

Endpoint `POST /api/v1/permissions/resolve` tylko rozstrzyga poziom. Nie wykonuje operacji. Instalator odrzuca BLACK już podczas planowania.
