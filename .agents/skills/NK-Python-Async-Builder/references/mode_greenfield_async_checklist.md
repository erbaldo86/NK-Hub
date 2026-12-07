# MODE_GREENFIELD_ASYNC (`v1.0.0-Generation`)
> Async in `.staging/lanes/<lane_id>/` Contract-First.
## 1. Contract-First
1. Piano/target (read_file <= 800); BaseModel (ConfigDict(strict=True, extra="forbid")), <= 350 righe.
2. WAL deterministic_api_cache.py, safe_cleanup_dev_servers.py --lane-id <id>, no MagicMock.
## 2. Statici/NVMe (`batch <= 3`)
```powershell
ast_guard_validator.py --stage-dir NK_Hub/.staging --overlay-staging --lane-id <id> --quality-diff --allowed-files "<f>" --json
platform_runner.py --pytest-isolated --overlay-staging --lane-id <id> --workspace-root NK_Hub --targets <t> --json
builder_mutation_gate.py --target-file <py> --test-targets <t> --stage-dir NK_Hub/.staging --lane-id <id> --workspace-root NK_Hub --json
```
## 3. 2-Strike
1. auto_heal_pipeline.py --diagnose-slice --lane-id <id> --target-file <f> --test-cmd "<c>" --json.
2. 2 fail stop; nk_transcript_tools.py report-conflict (0).
