# Checklist JIT: MODE_SURGICAL_REFACTOR (`v1.0.0-Generation`)
> Refactoring/UI in `.staging/lanes/<lane_id>/`.
## 1. Grounding
1. `implementation_plan.md`, `ui_consolidated_spec_*.json`, target (`<=800`).
2. `safe_cleanup_dev_servers.py --workspace-root "<root>" --lane-id <id> --lease-op <op>`.
## 2. Statici, NVMe, Mutazione (`batch <= 3`)
```powershell
ast_guard_validator.py --stage-dir NK_Hub/.staging --overlay-staging --lane-id <id> --quality-diff --allowed-files "<f>" --allowed-mutations "<m>" --json
rsi_convergence_engine.py --vibe-check --lane-id <id> --root NK_Hub --profile refactor_rsi --strict-verify --json
platform_runner.py --pytest-isolated --overlay-staging --lane-id <id> --workspace-root NK_Hub --targets <t> --json
builder_mutation_gate.py --target-file <py> --test-targets <t> --stage-dir NK_Hub/.staging --lane-id <id> --workspace-root NK_Hub --json
```
* UI: `oracle_evaluator_l3.py --expected <spec> --actual <html> --json`. Fail: `auto_heal_pipeline.py --diagnose-slice --lane-id <id>`; `2-Strike`.