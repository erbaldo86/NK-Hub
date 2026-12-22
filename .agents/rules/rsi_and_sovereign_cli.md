---
trigger: model_decision
description: "CLI sovrane NK Hub LeanCore v5.1: ADR MADR-Lite, RSI loop, Tensor RSI, AppSec e verify."
---
# CLI Sovrane ADR e RSI
* Valida architettura con `python -B -u scripts/adr_engine.py --verify --check-invariants --json`.
* Esegui convergenza RSI con `python -B -u scripts/rsi_loop.py --check-gate --json` e `scripts/tensor_rsi.py`.
* Verifica statica/AppSec con `scripts/ast_guard_validator.py --target scripts` e `scripts/dast_sandbox_runner.py`.
* Validazione profonda pre-release con `scripts/nk_verify_engine.py --out-dir <dir>` (output stdout compatto).
* Esegui `pytest` diretto su NTFS locale (`python -B -u -m pytest -q --tb=short --no-header --maxfail=3`).
