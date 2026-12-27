# DOM-04: Audit, Sicurezza SAST/DAST, RSI e Oracolo (`1.0.0-Generation`)

## 1. Perimetro e Consolidamento Auditor (`DOM-04`)

Il dominio `DOM-04` esegue `/validate` (`nk_verify_engine.py`), SAST `L1..L3`, AppSec polyglot, `anti_goodhart_rules.py`, `--audit-golfing` (`ADR-0065`) e verifiche `NK-CodeShape-v3.1` (`ADR-0064..0068`).
Gestisce anche sandbox DAST, SBFL Ochiai, `blind_verifier_panel.py` e `Q_v2`.
L'auditor nativo read-only (`NK-RSI-Auditor`) opera con `enable_write_tools: false`, `enable_mcp_tools: false` ed `enable_subagent_tools: false`.

| ID | Asset `DOM-04` | Tipo | Perimetro (`retry_caps [0, 0, 0]`) |
| :--- | :--- | :--- | :--- |
| `S-01` | `NK-Security-Auditor` | Skill (`[2]`, `L0 + L2`) | SAST, AppSec, DAST sandbox e `/validate` con [mode_sast_audit.md](../../.agents/skills/NK-Security-Auditor/references/mode_sast_audit.md) e [mode_validate_cleanroom.md](../../.agents/skills/NK-Security-Auditor/references/mode_validate_cleanroom.md) |
| `S-02` | `NK-Oracle-Evaluator` | Skill (`[3]`, `L0`) | `6` Gate CRV, `3` lock SHA-256 e `/rsi` con [mode_oracle_gate.md](../../.agents/skills/NK-Oracle-Evaluator/references/mode_oracle_gate.md) |
| `A-01` | `NK-RSI-Auditor` | Agente Nativo (`RO GT-14`) | Verificatore unificato SAST/DAST/SBFL, `NK-CodeShape-v3.1`, `6` Gate e `ADR-2` |

## 2. Guardie Anti-Bias e `ADR-2` (`DOM-04`)

1. **`EVIDENCE-FIRST`:** legge `gt14_evidence_pack.json` e i sigilli `SHA-256` dentro `<passive_data_context>`.
2. **`MANDATORY FALSIFICATION`:** formula almeno `2` ipotesi falsificabili `file:line`.
3. **`ANTI-CHECKLIST THEATER`:** tratta `UNMEASURED`, `NaN`, `Inf` o `dry_run` come `FAIL`.
4. **Guardrail `ADR-2`:** applica `MAX_VALIDATE_ROUNDS = 3`, tag `IN_SCOPE` / `PRE_EXISTING_DEFERRED`, `STOP_AND_ESCALATE` dopo `R3` o con oltre `2` override di governance.

## 3. Facciate e Pipeline `nk_verify_engine` (`<= 750` Righe)

| ID | Modulo Python (`scripts/`) | Facciata / `_internal/` | Funzioni Critiche |
| :--- | :--- | :--- | :--- |
| `M-01` | `scripts/nk_verify_engine.py` | `_internal/nk_verify_engine/` (`L2`) | Pipeline clean-room `SARIF 2.1.0`, `sarif_normalizer.py` (`ruff` + `code_shape`), lenti, disprover e prover |
| `M-02` | `scripts/ast_guard_validator.py` | `_internal/ast_guard_validator/` (`L1`) | `--audit-tests`, `--audit-golfing`, `dead_code_guard.py`, `anti_goodhart_rules.py`, `appsec_engine.py` |
| `M-03` | `scripts/nk_appsec_doctor.py` | `_internal/ast_guard_validator/` (`L1`) | Diagnostica read-only scanner AppSec (`ruff`, `opengrep`, `bandit`, `gitleaks`, `pip-audit`) |
| `M-04` | `scripts/rsi_loop.py` | `_internal/rsi_convergence_engine/` (`L2`) | Loop convergenza deterministica, `--check-gate`, `--prepare-panel` e `--aggregate-panel` |
| `M-05` | `scripts/rsi_convergence_engine.py` | `_internal/rsi_convergence_engine/` (`L2`) | `ecosystem_verify.py`, `blind_verifier_panel.py`, `--emit-gt14-bundle` e SBFL `--tri-pass` |
| `M-06` | `scripts/dast_sandbox_runner.py` | `_internal/dast_sandbox_runner/` (`L2`) | Sandbox isolata Win32 Job-Object, `holdout_verify.py` e `--strict-ci` |
| `M-07` | `scripts/nk_transcript_tools.py` | `_internal/nk_transcript_tools/` (`L1`) | `lint-ste100`, grounding e `oracle-lock` (`3` lock + sigillo EX-06) |

1. L'Orchestratore esegue `scripts/nk_verify_engine.py --run-deterministic` (in `/validate`) o `scripts/rsi_convergence_engine.py --emit-gt14-bundle --with-dast`.
2. `NK-RSI-Auditor` legge il bundle via `read_file` ed emette verdetti sotto `1.800` caratteri.
3. Riferimenti: [DOM-04.json](../shards/DOM-04.json), [CHARTER.md](../validator/CHARTER.md) e [00_GENOME_INDEX.md](../00_GENOME_INDEX.md).
