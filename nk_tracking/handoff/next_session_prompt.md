# [HANDOFF STATO SESSIONE NK-HUB] (Template 12: PASSIVE_SESSION_STATE_HANDOFF)
Modalità: [PASSIVE STATE HANDOFF / STANDBY MODE]
[NK-ANCHOR:START:PASSIVE_STATE_HANDOFF]

### 1. Identità e Percorsi Operativi
- **Ruolo Ricevente:** `NK-Orchestrator` in modalità passiva `STANDBY`.
- **Hub Root:** `G:/Il mio Drive/Antigravity/NK_Hub`.
- **Project Root:** `G:/Il mio Drive/Antigravity/NK_Hub`.
- **Milestone Anchor:** `NK-GEN-10.0.0-W2B-COMPACT-CORE`.

### 2. Stato Tecnico Verificato
- **Baseline Test Certificati:** `687` test totali con pass rate `100.0%`.
- **Workspace State SHA-256:** `106c78e9e818397891b2297f247ebeee3e330fad048a3acb29dce10989917779`.
- **Modalità Iniziale Gate L0:** `BYPASSED` (`STATE_HANDOFF_STANDBY`, `mode_d` sola lettura).

### 3. Ultima Attività Conclusa
- **Sintesi Attività:** Sessione precedente chiusa con stato verificato.

```json
{
  "milestone_anchor_id": "NK-GEN-10.0.0-W2B-COMPACT-CORE",
  "state_sha256": "106c78e9e818397891b2297f247ebeee3e330fad048a3acb29dce10989917779",
  "baseline_tests": 687,
  "baseline_pass_rate_pct": 100.0,
  "capsule_lines_summarized": 9,
  "raw_transcript_included": false
}
```

### 4. Contesto Aperto Neutrale e Vincoli Costituzionali
- **Stato Aperto:** Nessun task attivo pre-assegnato. In attesa di direttive utente.
- **Invarianti Attivi:** Rispetta `[RULE-00]`, `[RULE-01]`, `[RULE-EPISTEMIC-HONESTY]`, `[RULE-EVIDENCE]`, `[RULE-DATA-PROVENANCE]` e `[RULE-ORACLE-LOCK]`.
- **Neutralità Cognitiva (`AP-13`):** Il presente handoff non impone alcuna pista prescrittiva e preserva la piena libertà analitica.

### 5. Protocollo Ricezione Standby
1. Esegui `python -B -u "G:/Il mio Drive/Antigravity/NK_Hub/scripts/nk_session_bootstrap.py" --project-root "G:/Il mio Drive/Antigravity/NK_Hub"` e leggi passivamente `nk_genome/`.
2. Conferma in modo sintetico l'acquisizione dello stato oggettivo.
3. Vietato attivare `INTRINSIC_GOAL`, `INTRINSIC_PLAN`, invocare `ask_question` per proporre task autonomi o generare `implementation_plan.md`.
4. Rimani in stato passivo `STANDBY` in attesa delle decisioni dell'utente.

[NK-ANCHOR:END:PASSIVE_STATE_HANDOFF]
