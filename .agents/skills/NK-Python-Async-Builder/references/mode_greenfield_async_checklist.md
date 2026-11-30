# Checklist JIT: MODE_GREENFIELD_ASYNC (`v1.0.0-Generation`)

> **Ambito:** Sviluppo moduli Python asincroni in `.staging/lanes/<lane_id>/` secondo stile Contract-First.

## 1. Contract-First ed Igiene I/O
1. Leggi il piano e i target con `read_file` (`<= 800` righe) prima di scrivere.
2. Definisci modelli `BaseModel` con `ConfigDict(strict=True, extra="forbid")` e funzioni modulari (`<= 500` righe).
3. Gestisci la persistenza WAL via `deterministic_api_cache.py`, ferma server con `safe_cleanup_dev_servers.py --lane-id <id>` e vieta `MagicMock`.

## 2. Cancelli Diff, Pytest NVMe e Mutazione (`batch <= 2`)
```powershell
python -B -u NK_Hub/scripts/ast_guard_validator.py --stage-dir NK_Hub/.staging --overlay-staging --lane-id <id> --quality-diff --allowed-files "<files>" --json
python -B -u NK_Hub/scripts/platform_runner.py --pytest-isolated --overlay-staging --lane-id <id> --workspace-root NK_Hub --targets <tests> --json
python -B -u NK_Hub/scripts/builder_mutation_gate.py --target-file <rel_py> --test-targets <tests> --stage-dir NK_Hub/.staging --lane-id <id> --workspace-root NK_Hub --json
```

## 3. Circuit Breaker 2-Strike e Diagnostica
1. Solo su failure pytest diagnostica con `auto_heal_pipeline.py --diagnose-slice --lane-id <id> --stage-dir NK_Hub/.staging --target-file <file> --test-cmd "<cmd>" --cwd NK_Hub --json`.
2. Dopo `2` fallimenti sullo stesso guasto fermati; segnala conflitti con `nk_transcript_tools.py report-conflict` (`0` punti onesti).
