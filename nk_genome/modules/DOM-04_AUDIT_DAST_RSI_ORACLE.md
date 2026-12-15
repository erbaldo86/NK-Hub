# DOM-04: Audit, Sicurezza SAST/DAST, RSI e Oracolo (`v1.0.0-Generation`)

## 1. Perimetro e Consolidamento Auditor (`DOM-04`)

Il dominio `DOM-04` esegue SAST `L1..L3`, AppSec polyglot fail-honest, `anti_goodhart_rules.py`, `QD-INTERNAL-MAX-LOC` (`<= 600`) e `4` invarianti `G_hard` ADR. Gestisce anche sandbox DAST, SBFL `--tri-pass`, `blind_verifier_panel.py` e `Q_v2` (`1.0.0-Generation`).
L'unico auditor nativo read-only (`NK-RSI-Auditor`) opera con `enable_write_tools: false`, `enable_mcp_tools: false` ed `enable_subagent_tools: false`.
Ogni skill `DOM-04` usa `SKILL.md` compatto e carica `references/mode_*.md` JIT (`retry_caps [0, 0, 0]`).

| ID | Asset `DOM-04` | Tipo | Perimetro (`retry_caps [0, 0, 0]`) |
| :--- | :--- | :--- | :--- |
| `S-01` | `NK-Security-Auditor` | Skill (`[2]`, `L0 + L2`, `Producer`) | SAST `L1..L3`, AppSec, CoVe, DAST sandbox ed RCA Ochiai con [mode_sast_audit.md](../../.agents/skills/NK-Security-Auditor/references/mode_sast_audit.md) |
| `S-02` | `NK-Oracle-Evaluator` | Skill (`[3]`, `L0`, `Producer`) | `6` Gate CRV, `1:1`, `3` lock SHA-256 con [mode_oracle_gate.md](../../.agents/skills/NK-Oracle-Evaluator/references/mode_oracle_gate.md) |
| `A-01` | `NK-RSI-Auditor` | Agente Nativo (`RO GT-14`) | Verificatore unificato SAST/DAST/SBFL, `6` Gate, `q_v2 >= 100.0`, `G_hard == 1` |

## 2. Guardie Anti-Bias e Dual-Track RSI (`DOM-04`)

`NK-RSI-Auditor` applica `4` guardie Anti-Bias prima di ogni verdetto:
1. **`EVIDENCE-FIRST`:** Legge `gt14_evidence_pack.json` (dopo `strip_l3_persuasive_narrative`) e i sigilli `SHA-256` dentro `<passive_data_context>`.
2. **`MANDATORY FALSIFICATION`:** Formula almeno `2` ipotesi falsificabili `file:line`.
3. **`ANTI-CHECKLIST THEATER`:** Tratta `UNMEASURED`, `NaN`, `Inf` o `dry_run` come `FAIL`.
4. **`FAIL-CLOSED E MINORITY-VETO`:** Applica quorum cieco in `Mode A` ed emette `gaming_penalty: -10.000` su test-gaming.

## 3. Facciate, Moduli e Protocollo `Dual-Execution` `GT-14` (`<= 600` LOC)

| ID | Modulo Python (`scripts/`) | Facciata / `_internal/` | Funzioni Critiche |
| :--- | :--- | :--- | :--- |
| `M-01` | `scripts/ast_guard_validator.py` | `_internal/ast_guard_validator/` | `--audit-tests`, `dead_code_guard`, `anti_goodhart_rules`, `--appsec`/`--polyglot-lint` (`UNVERIFIED`/`TOOL_MISSING`) |
| `M-02` | `scripts/rsi_convergence_engine.py` | `_internal/rsi_convergence_engine/` | `blind_verifier_panel.py`, `ecosystem_verify` (`q_v2 >= 100.0`, `495` test / `95` contratti), `command_ledger` |
| `M-03` | `scripts/dast_sandbox_runner.py` | `_internal/dast_sandbox_runner/` | `project_profile.py`, `nk_fe_cache`, `holdout_verify.py`, `--strict-ci` (`PASS_WITH_UNVERIFIED`/`UNVERIFIED`) |
| `M-05` | `scripts/rsi_convergence_engine.py --sbfl` | `_internal/sbfl_pytest_bridge/` | Spettri Ochiai `--tri-pass`, `def_use_weights` AST e `--hybrid-fl` sotto `80` token |
| `M-06` | `scripts/nk_transcript_tools.py` | `_internal/nk_transcript_tools/` | `lint-ste100`, `oracle_policy`, `oracle-lock` (`3` lock + `seal-local` EX-06) |

1. L'Orchestratore esegue `scripts/rsi_convergence_engine.py --emit-gt14-bundle --with-dast` salvando in `nk_diagnostics/`.
2. `NK-RSI-Auditor` legge il bundle via `read_file` ed emette verdetti sotto `1.800` caratteri.
3. Riferimenti shard: [DOM-04.json](../shards/DOM-04.json) e [00_GENOME_INDEX.md](../00_GENOME_INDEX.md).
