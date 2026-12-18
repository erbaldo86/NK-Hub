---
name: swarm
description: Esecuzione parallela multi-lane su NK_Hub in .staging/lanes/ con fanout massimo 3.
---
# Workflow `/swarm` (Solo `NK_Hub`)

1. **Scope:** Operazioni su `NK_Hub` con `workspace="inherit"` e lane isolate in `.staging/lanes/<lane_id>/`. Vietato `workspace="share"` o `"branch"` su `NK_Hub`.
2. **Capsula:** Assegna un `declared_write_set` disgiunto a ciascuna lane e rispetta `fanout <= 3`. Usa `nk_wave_dispatch.py` oppure `invoke_subagent` tipizzato (`NK-Builder-Agent`, `NK-Specifier-Agent`, `NK-RSI-Auditor`, `NK-Scribe-Agent`).
3. **Esecuzione:** Lancia i subagent con `invoke_subagent` e aggiorna la lane esistente con `send_message`. Applica i 4 principi Karpathy prima di scrivere codice.
4. **Ricevuta:** Ogni subagent restituisce una ricevuta inferiore a `1.800` caratteri con file toccati, controlli eseguiti e rischi residui.
