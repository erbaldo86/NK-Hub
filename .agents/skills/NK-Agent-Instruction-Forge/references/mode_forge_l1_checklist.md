# Checklist JIT: MODE_FORGE_L1 (`v1.0.0-Generation`)

> **Ambito:** Forgiatura file `.md` e regole L1 in `.staging/lanes/<lane_id>/.agents/`.

## 1. Grounding ed Integrità
1. Leggi `nk_genome/implementation_plan.md` e verifica i flag CLI reali negli script Python.
2. Conserva `<rsi_micro_loop>`, `1.0.0-Generation` e `skill_golden_eval_set.json`.
3. Imposta `enable_subagent_tools: false` ed `enable_mcp_tools: false` sui sub-agenti foglia.

## 2. ASD-STE100 e Verifica Lane
1. Scrivi frasi attive `<= 20` parole senza trattini spaziati fuori dai blocchi di codice.
2. Limita i batch a `2` file, applica `2-Strike` e verifica i gemelli:

```powershell
python -B -u NK_Hub/scripts/nk_transcript_tools.py lint-ste100 --file <file> --strict --json
python -B -u NK_Hub/scripts/nk_registry_indexer.py --sync-staging --lane-id <id> --verify --json
python -B -u NK_Hub/scripts/rsi_convergence_engine.py --vibe-check --lane-id <id> --root NK_Hub --profile ste100_rsi --strict-verify --json
```

3. Verifica `Q_v2(S_k) = 100.0`, `G_hard == 1` e `VIBE_STATIC_PASS`; segnala conflitti con `nk_transcript_tools.py report-conflict`.
