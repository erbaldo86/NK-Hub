---
name: teamwork
description: Pod verticale isolato su applicazioni esterne in NK Proget/Locale/* con workspace branch.
---
# Workflow `/teamwork` (Solo `NK Proget/Locale/*`)

1. **Scope:** Sviluppo e refactor su progetti esterni in `NK Proget/Locale/*` tramite `workspace="branch"`. Vietato invocare `/teamwork` su `NK_Hub` o `NK Proget/Online/`.
2. **Capsula:** Definisci percorso target del progetto locale, criteri di verifica `--external-app` e confini del branch isolato.
3. **Esecuzione:** Avvia il pod con `invoke_subagent` su branch dedicato e coordina le iterazioni con `send_message`. Verifica test e build con `platform_runner.py --external-app`.
4. **Ricevuta:** Il pod restituisce una ricevuta inferiore a `1.800` caratteri con esito test, commit sul branch e stato integrazione.
