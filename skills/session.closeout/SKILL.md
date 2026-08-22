---
name: session.closeout
description: Składa bounded closeout wyłącznie z mechanicznie zweryfikowanego handoveru i stanu sesji.
contract: contract.v2.yaml
---

# Session Closeout v1

Workflow zależy od `professional.handover` i używa jego zweryfikowanego raportu jako jedynego
źródła podsumowania, decyzji, ryzyk i context handoff. Dodaje persistowane Garage oraz istniejący
`next_concrete_step`; gdy go brak, zwraca jawne `UNKNOWN`.

Nie publikuje do Obsidian ani innego systemu. Bez zweryfikowanego connectora output zawsze zawiera
`BLOCKED_UNTIL_VERIFIED_CONNECTOR` i `execution_claimed: false`. Engine replayuje cały closeout.
