---
name: swarm
description: Esecuzione parallela multi-lane su tutti i piani dell'ecosistema sotto coord_leases.json, 2PC, Gate-0/Gate #2 ed EX-06.
---
# Workflow `/swarm` (Ecosistema Multi-Piano)

1. **Scope:** Operazioni parallele utilizzabili liberamente su qualsiasi piano dell'ecosistema (incluso `platform/NK Core` e progetti applicativi), anche combinate con `/teamwork`, con `workspace` in `"inherit"`, `"branch"` o `"share"` in base all'isolamento richiesto. Resta vietato toccare `NK Proget/Online/`.
2. **Coordinamento e Lease:** Ogni lane dichiara un `declared_write_set` disgiunto e validato contro `coord_leases.json` (con verifica HMAC opzionale o richiesta dal piano). Fanout predefinito `DEFAULT_MAX_FANOUT = 3`, estendibile fino a `HARD_MAX_FANOUT = 6` solo con `user_override=True`.
3. **Gate e Integrita:** Ogni wave parallela rispetta i controlli `2PC`, `Gate-0`/`Gate #2` ed `EX-06` prima di qualsiasi promozione o scrittura in produzione. Usa `nk_wave_dispatch.py` oppure `invoke_subagent` tipizzato (`NK-Builder-Agent`, `NK-Specifier-Agent`, `NK-RSI-Auditor`, `NK-Scribe-Agent`).
4. **Esecuzione e Ricevuta:** Lancia i subagent con `invoke_subagent`, coordina le iterazioni con `send_message` e applica i 4 principi Karpathy. Ogni subagent restituisce una ricevuta inferiore a `1.800` caratteri con file toccati, controlli eseguiti e rischi residui.
