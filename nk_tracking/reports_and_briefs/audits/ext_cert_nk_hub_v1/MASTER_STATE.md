# MASTER_STATE — External Clean-Room Certification (`ext_cert_nk_hub_v1`)

> **Aggiornato:** `2026-12-20T11:36:00+01:00` *(post-rebase su `ADR-0048` live di `cabina_remed_r1`)*
> **Fase completata:** **`7 / 7 — CERTIFICAZIONE COMPLETATA & REBASED SU `ADR-0048`**
> **Verdetto Blind Panel Finale `k=2` (recheck post-fix):** **`CERTIFIED_PASS` — Media `9.5 / 10`** (`Certifier A: 9.6 / 10`, `Certifier B: 9.4 / 10`, `0` bloccanti)
> **Lane Master (pronta per promozione 2PC):** `.staging/lanes/nk_cert_audit_r1/` (**`46` file**, `0` `__pycache__`/`.pyc`, rebased su `DECISIONS.md` live `ADR-0048`)
> **SHA-256 manifest lane (post-rebase, verificato):** `e4996275b05d18cce4b431e2bf641e4c17dfb37e4aef6415a7f91735170c1e8e`
> **Produzione `NK_Hub`:** `100% RO` da questo audit (`cabina_remed_r1` già promossa dall'utente alle `11:17:08`, **`3/3` lock `VERIFIED`**)
> **Sorgenti `NK-Addon-Copilot`:** `100% RO` (`86` file, `identical=True`, `6e0ed05784dd83e65fdea6e968fd97701e6b63867bfa245d87cd557039321240`)
> **Mirror temporaneo `scratch/mirror_nk_cert_r1/`:** **Rimosso** (`scratch/` pulita; `163` file audit intatti in `ext_cert_nk_hub_v1/`)

## Risultati Finali Certificati (`final_cert/`)
* `ADR (--verify --check-invariants)`: **`50/50 PASS`** (`ADR-0048` live + `ADR-0049`/`ADR-0050`, `epoch8=859eb71b`, `0` violazioni, `nk_verify_engine/**/*.py = 2383/2400`)
* `RSI Gate (--check-gate)`: **`PASS`** (`g_hard=1`, `q_v2=100.0`, `failed=[]`)
* `AST Guard (mirror)`: **`0` violazioni**, `0` `sast_critical`
* `Linters (23 script)`: **`ruff=0`, `mypy=0`, `bandit=0` (`0` warning)**
* `Pytest isolato`: **`1150/1150 PASS`** (`51.59s` post-rebase; `1100/1100` pre-rebase; `0` failed, `0` errors, `0` skipped)
* `QBM v4.3` (mirror sincronizzato pre-rebase): **`1100/1100` passati, `0` falliti, `0` regressioni non-lock** (`stmt=92.41%`, `branch=86.21%`, `comb=90.62%`)
* `Calibrazione M7`: **`30/30 TP, 0 FP, 13/13 TN, 0 FN`** (`recall=1.0`, `precision=1.0`, `f1=1.0`, `f2=1.0`, `fpr=0.0`, `passed_gate=True`)
* Ricevuta post-rebase: [final_cert/09_post_cabina_rebase_verify.json](final_cert/09_post_cabina_rebase_verify.json)

## Fix Finali Fase 7 Applicati Prima della Certificazione
* `FC-A-01` (`P1` bloccante): ReDoS `O(2^N)` risolto in `validator_routing.py:39` (`[^\s\"'`<>|*?/\\]+`) + test.
* `FC-A-02` (`P2`): filtro `_BLOCKED_SYMBOLS` + `sys.stdlib_module_names` in `prover_sandbox.py:174-189` + test.
* `FC-A-04` (`P3`): `forbid_layer_dep` fail-closed + `sys.path` ripristinato in `try/finally` in `tier_classifier.py:540-578` + test.
* `FC-A-05` (`P3`): ancestor reparse check in `handoff_contract.py:202-209` + test junction reale.
* `FC-B-03` (`P3`): rimosso `# nosec B105` obsoleto in `lens_panel.py:23` (`0` warning Bandit).

## Azione Mattutina (10 secondi)
Aprire **[MORNING_CERTIFICATION_REPORT.md](MORNING_CERTIFICATION_REPORT.md)** Sezione 5, copiare e lanciare il blocco PowerShell 5.1 per eseguire `--promote-staging --dry-run`, promozione live 2PC con `$env:NK_GOVERNANCE_TOKEN`, controlli post-promozione e `git commit`.

## Indice Documenti Audit
* **[MORNING_CERTIFICATION_REPORT.md](MORNING_CERTIFICATION_REPORT.md)**
* [FINDINGS_LEDGER.json](FINDINGS_LEDGER.json) (`v2.0-FINAL`, `phase_completed=7`)
* [E2E_TEAMWORK_REPORT.md](E2E_TEAMWORK_REPORT.md)
* [rsi_rounds/RSI_HARDENING_SUMMARY.md](rsi_rounds/RSI_HARDENING_SUMMARY.md)
* [REMEDIATION_LOG.md](REMEDIATION_LOG.md) · [REMEDIATION_PLAN.md](REMEDIATION_PLAN.md)
* [CABINA_HANDOFF.md](CABINA_HANDOFF.md) · [AUDIT_L2_L3_REPORT.md](AUDIT_L2_L3_REPORT.md)
