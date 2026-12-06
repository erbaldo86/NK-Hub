# Checklist JIT: MODE_FORGE_L1 (`v1.0.0-Generation`)
> `.md`/L1 in `.staging/lanes/<lane_id>/.agents/`.
## 1. Grounding
1. Leggi `implementation_plan.md`; verifica flag CLI reali.
2. Conserva `<rsi_micro_loop>`, `1.0.0-Generation`, `skill_golden_eval_set.json`.
3. Foglie: `enable_subagent_tools: false`, `enable_mcp_tools: false`.
## 2. STE100 e Lane (`batch <= 3`)
1. Frasi `<= 20` parole senza trattini spaziati; `batch <= 3`, `2-Strike`:
```powershell
nk_transcript_tools.py lint-ste100 --file <f> --strict --json
nk_registry_indexer.py --sync-staging --lane-id <id> --verify --json
rsi_convergence_engine.py --vibe-check --lane-id <id> --root NK_Hub --profile ste100_rsi --strict-verify --json
```
2. `Q_v2=100.0`, `G_hard==1`, `VIBE_STATIC_PASS`; `report-conflict` su conflitti.