---
name: teamwork
description: Pod verticale isolato utilizzabile su tutti i piani dell'ecosistema, anche combinato con /swarm, sotto coord_leases.json, 2PC, Gate-0/Gate #2 ed EX-06.
---
# Workflow `/teamwork` (Ecosistema Multi-Piano)

1. **Scope:** Sviluppo e refactor verticali utilizzabili liberamente su tutti i piani dell'ecosistema (`platform/NK Core`, strumenti interni e progetti applicativi), anche in combinazione con `/swarm`, scegliendo `workspace` tra `"inherit"`, `"branch"` e `"share"`. Resta vietato toccare `NK Proget/Online/`.
2. **Coordinamento e Lease:** Prima dell'avvio dichiara il percorso target, i confini di scrittura disgiunti in `coord_leases.json` e i criteri di verifica appropriati al profilo del repository (incluso `platform_runner.py --external-app` per progetti esterni).
3. **Gate e Integrita:** Tutte le modifiche convergono attraverso `2PC`, `Gate-0`/`Gate #2` ed `EX-06`; nessun pod puo scavalcare i controlli di integrita o i sigilli attivi.
4. **Esecuzione e Ricevuta:** Avvia il pod con `invoke_subagent`, coordina le iterazioni con `send_message` e rispetta il fanout `DEFAULT_MAX_FANOUT = 3` (`HARD_MAX_FANOUT = 6` solo con `user_override=True`). Il pod restituisce una ricevuta inferiore a `1.800` caratteri con esito test, stato branch/staging e rischi residui.
