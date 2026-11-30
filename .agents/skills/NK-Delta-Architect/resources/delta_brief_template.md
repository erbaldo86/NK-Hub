# 🔧 NK-Delta-Architect: Delta Brief Template (`v1.0.0-Generation`)

> **Ambito:** Template a 4 Blocchi (`[RULE-02.5 / RULE-02.6]`, `[RULE-STE100]`).

## 📋 Metadati
- **Target Node / Scope / Anchor / Breaker:** `[Nodo]` | `[BUG_FIX|MODIFICATION|FEATURE|REFACTOR|UI_UX]` | `[NK-GEN-...]` | `[Tentativo X di 2]`

### 🎯 BLOCCO 1: Obiettivo e Brief Anchor Capsule (`<= 1200` tok)
- **Task e Regressioni da Evitare:** `[Descrivi modifica ed effetti collaterali da evitare]`
- **Anchor:** `{{MILESTONE_ANCHOR_ID}}` | `{{BRIEF_SUMMARY_EXTRACT}}` | Pentad `nk_genome/`

### 📍 BLOCCO 2: Perimetro Chirurgico
- **File Autorizzati:** `.staging/lanes/<lane_id>/{{RELATIVE_PATH}}` | **Simboli:** `{{TARGET_SYMBOLS}}` (zero modifiche fuori elenco).

### 🔍 BLOCCO 3: Two-Stage Grounding (`[RULE-02.5]`)
1. Leggi `SKILL.md`, [`mode_surgical_refactor_checklist.md`](../references/mode_surgical_refactor_checklist.md) e `nk_genome/implementation_plan.md` (`<= 800` righe).
2. Per UI leggi `nk_tracking/reports_and_briefs/ui_consolidated_spec_*.json` (Stage A) e i file target (Stage B).

### ⚙️ BLOCCO 4: Istruzioni, Verifiche e Ricevuta v3.0
1. Ferma server con `safe_cleanup_dev_servers.py --workspace-root "<root>" --lane-id <id> --lease-op <op>`; modifica in `.staging/lanes/<lane_id>/` (`<= 2` per step, `UTF-8`).
2. Valida `[RULE-EPISTEMIC-HONESTY]`, `ast_guard_validator.py --lane-id <id> --quality-diff`, `rsi_convergence_engine.py --vibe-check --lane-id <id> --profile refactor_rsi --strict-verify --json` e `platform_runner.py --pytest-isolated --overlay-staging --lane-id <id>`.
3. Usa `builder_mutation_gate.py --lane-id <id>` su Python `Mode A/B`, `auto_heal_pipeline.py --diagnose-slice --lane-id <id>` su failure e `oracle_evaluator_l3.py --json` per HTML UI.
4. Salva report in `scratch/` e invia **Worker Execution Receipt** (`< 1.800` char):

````markdown
### 📋 WORKER EXECUTION RECEIPT (v3.0)
- **Stage A/B:** `read_file` su `implementation_plan.md` (`{{MILESTONE_ANCHOR_ID}}`), `ui_consolidated_spec_*.json` e `{{FILE_PATH}}` (L{{START}}..L{{END}}).
- **Staging & Evidence:** `.staging/lanes/<lane_id>/{{TARGET_PATH}}` | `ast_guard_validator.py`, `platform_runner.py --pytest-isolated` (`exit_code: 0`).
- **RSI Status:** `CONVERGED_OPTIMAL` (`Delta_k = 0`, `G_hard == 1`, `Q_v2(S_k) = 100.0`, `refactor_rsi`).
````
