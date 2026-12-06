# Delta Brief (`v1.0.0-Generation`)
> `[RULE-02.5/02.6]`, `[RULE-STE100]` | `[Nodo]` | `[BUG_FIX|MODIFICATION|FEATURE|REFACTOR|UI_UX]` | `[NK-GEN-...]` | `[Tentativo X di 2]`
### BLOCCO 1: Obiettivo
* `[Modifica]` | `{{MILESTONE_ANCHOR_ID}}` | `{{BRIEF_SUMMARY_EXTRACT}}` | `nk_genome/`
### BLOCCO 2
* `.staging/lanes/<lane_id>/{{RELATIVE_PATH}}` | `{{TARGET_SYMBOLS}}`
### BLOCCO 3 ([RULE-02.5])
* SKILL.md, [checklist](../references/mode_surgical_refactor_checklist.md), implementation_plan.md (<=800), ui_consolidated_spec_*.json.
### BLOCCO 4: Receipt v3.0
1. safe_cleanup_dev_servers.py --workspace-root "<root>" --lane-id <id> --lease-op <op>; .staging/lanes/<lane_id>/ (batch<=3, UTF-8).
2. [RULE-EPISTEMIC-HONESTY], ast_guard_validator.py --lane-id <id> --quality-diff. rsi_convergence_engine.py --vibe-check --lane-id <id> --profile refactor_rsi --strict-verify --json. platform_runner.py --pytest-isolated --overlay-staging --lane-id <id>. builder_mutation_gate.py --lane-id <id>. auto_heal_pipeline.py --diagnose-slice --lane-id <id>, oracle_evaluator_l3.py --json:
```markdown
### RECEIPT (v3.0)
* A/B: {{MILESTONE_ANCHOR_ID}}, {{FILE_PATH}}.
* Staging: .staging/lanes/<lane_id>/{{TARGET_PATH}} (exit_code:0).
* RSI: CONVERGED_OPTIMAL (Delta_k=0, G_hard==1, Q_v2=100.0).
```