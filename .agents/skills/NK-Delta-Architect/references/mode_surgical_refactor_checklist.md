# Checklist JIT: MODE_SURGICAL_REFACTOR (`v1.0.0-Generation`)

> **Ambito:** Refactoring chirurgico multi-file e Frontend UI in `.staging/lanes/<lane_id>/`.

## 1. Grounding e Perimetro Blocco 2
1. Leggi `nk_genome/implementation_plan.md`, `nk_tracking/reports_and_briefs/ui_consolidated_spec_*.json` e i file target (`<= 800` righe).
2. Ferma eventuali server con `safe_cleanup_dev_servers.py --workspace-root "<root>" --lane-id <id> --lease-op <op>`. La lane `.staging/` isola già la produzione.

## 2. Controlli Statici e Frontend (`batch <= 2`)
```powershell
python -B -u NK_Hub/scripts/ast_guard_validator.py --stage-dir NK_Hub/.staging --overlay-staging --lane-id <id> --quality-diff --allowed-files "<files>" --allowed-mutations "<simboli>" --json
python -B -u NK_Hub/scripts/rsi_convergence_engine.py --vibe-check --lane-id <id> --root NK_Hub --profile refactor_rsi --strict-verify --json
```
- Usa `oracle_evaluator_l3.py --expected <spec> --actual <html_file> --json` solo per HTML e interfacce UI.

## 3. Pytest NVMe, Mutazione e 2-Strike
```powershell
python -B -u NK_Hub/scripts/platform_runner.py --pytest-isolated --overlay-staging --lane-id <id> --workspace-root NK_Hub --targets <test_files> --json
python -B -u NK_Hub/scripts/builder_mutation_gate.py --target-file <rel_py> --test-targets <test_files> --stage-dir NK_Hub/.staging --lane-id <id> --workspace-root NK_Hub --json
```
1. Su failure pytest diagnostica con `auto_heal_pipeline.py --diagnose-slice --lane-id <id>`.
2. Dopo `2` fallimenti fermati e segnala `2-Strike` senza promuovere da `.staging/`.
