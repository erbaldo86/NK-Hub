# Runbook Operativo Night-Shift Queue (`Mode A/B Z0`)

Questo runbook descrive il ciclo operativo sicuro della coda autonoma `nk_night_queue.py`.

## 1. Preparazione del Branch e del Grant Notturno

1. Verifica che il repository si trovi in stato pulito senza modifiche non impegnate.
2. Attiva un branch dedicato `night/<queue_id>` dal terminale utente:
   `python -B -u scripts/nk_night_queue.py --root . --checkout-night-branch --queue-id nq_20261218`
3. Autorizza la sessione con grant `TIER_B_OVERNIGHT` limitato ai branch `night/*`:
   `python -B -u scripts/nk_night_queue.py --root . --authorize-overnight --conv-id <CID>`

## 2. Inizializzazione ed Esecuzione

1. Inizializza la coda con i job JSON desiderati (`mode=A`, `mode=B` o `AUTO`):
   `python -B -u scripts/nk_night_queue.py --root . --init --queue-id nq_20261218 --conv-id <CID> --mode B --jobs-json jobs.json`
2. Avvia l'orchestratore Mode B (`max_child_spawns=0` nei worker figli):
   `python -B -u scripts/nk_night_queue.py --root . --run --conv-id <CID> --model flash --json`
3. Controlla lo stato corrente in qualsiasi momento:
   `python -B -u scripts/nk_night_queue.py --root . --status --conv-id <CID> --json`

## 3. Arresto di Emergenza, Sblocco e Morning Report

1. Arresto immediato (`STOP_QUEUE` sentinel):
   `python -B -u scripts/nk_night_queue.py --root . --stop --reason "arresto_manuale"`
2. Rimozione sentinel dopo verifica umana (`--clear-stop` CLI o azione MCP `queue_clear_stop`):
   `python -B -u scripts/nk_night_queue.py --root . --clear-stop --json`
3. Archiviazione coda terminale e lettura del report mattutino non tracciato in Git:
   `python -B -u scripts/nk_night_queue.py --root . --archive --report --conv-id <CID>`
   Il report viene salvato in `nk_tracking/reports_and_briefs/MORNING_REPORT_<YYYYMMDD>_<queue_id>.md`.
