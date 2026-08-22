---
name: core.anti-drift
description: Chroni aktywną misję przed side ideas i niejawnie zmienionym priorytetem.
contract: contract.v2.yaml
---

# Anti-Drift v1

Skill wylicza projekcję aktywnej misji, klasyfikację wiadomości i prawo do mutacji.
`SIDE_IDEA` oraz `GARAGE_ITEM` zachowują aktywną misję, zapisują element Garage przez RuntimeV2
i blokują wykonanie. Mutację celu dopuszczają wyłącznie jawne `MISSION_CORRECTION` lub
`NEW_PRIORITY`. Skill nie zastępuje evidence audit należącego do `audit.anti-shortcut`.

Brak aktywnej misji lub bieżącej wiadomości daje UNKNOWN/BLOCKED. Engine replayuje cały output.
