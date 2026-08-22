---
name: core.session-mode
description: Ustala dokładnie jeden primary session mode i jawny support state.
contract: contract.v2.yaml
---

# Session Mode v1

Skill deterministycznie ustala jeden z dziewięciu trybów Konstytucji. Aktywna misja może
pozostać w `support_state`, ale drugi primary mode jest zabroniony. Skill nie uruchamia pracy,
nie zmienia celu i nie zastępuje routera. Brak bieżącej wiadomości kończy się UNKNOWN/BLOCKED.

Engine replayuje builder i wymaga dokładnej zgodności `primary_mode` oraz `support_state`.
