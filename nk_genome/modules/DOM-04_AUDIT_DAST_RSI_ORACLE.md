# DOM-04: Audit, Sicurezza SAST/DAST, RSI e Oracolo (`v1.0.0-Generation`)

## 1. Perimetro e Consolidamento Gemini 4 (`DOM-04`)

Il dominio `DOM-04` esegue validazione SAST `L1..L3`, sandbox DAST sharded, localizzazione SBFL, `6` Gate CRV e `Q_v2` (`NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`).
Tutti gli auditor lavorano in sola lettura con `enable_write_tools: false`, `enable_mcp_tools: false` ed `enable_subagent_tools: false`.
Ogni skill `DOM-04` usa `SKILL.md` compresso (`<= 40` righe) e carica `references/mode_*.md` (`<= 25` righe) JIT.

| ID | Asset `DOM-04` | Tipo | Perimetro (`patch_version: 14`, `retry_caps [0, 0, 0]`) |
| :--- | :--- | :--- | :--- |
| `S-01` | `NK-Security-Auditor` | Skill (`[5]`, `L0 + L2`, `Producer`) | Audit SAST `L1..L3` e CoVe con [mode_sast_audit.md](../../.agents/skills/NK-Security-Auditor/references/mode_sast_audit.md) |
| `S-02` | `NK-Oracle-Evaluator` | Skill (`[6]`, `L0`, `Producer`) | `6` Gate CRV, `4` lock SHA-256 con [mode_oracle_gate.md](../../.agents/skills/NK-Oracle-Evaluator/references/mode_oracle_gate.md) |
| `S-03` | `NK-Dynamic-Sandbox-StressTester` | Skill (`[7]`, `L0`, `Producer`) | Sandbox DAST tri-stato ed E2E con [mode_dast_e2e.md](../../.agents/skills/NK-Dynamic-Sandbox-StressTester/references/mode_dast_e2e.md) |
| `S-04` | `NK-Bug-Diagnostic-Engine` | Skill (`[8]`, `L0`, `Producer`) | RCA Ochiai e False Bug Gate con [mode_rca_sbfl.md](../../.agents/skills/NK-Bug-Diagnostic-Engine/references/mode_rca_sbfl.md) |
| `A-01` | `NK-RSI-Auditor` | Agente Nativo (`RO GT-14`) | Verificatore `6` Gate, `q_v2 >= 100.0`, `G_hard == 1` e parità `6/6` `nk-gate` |
| `A-02` | `NK-Security-DAST-Auditor` | Agente Nativo (`RO GT-14`) | Auditor SAST, DAST sharded e SBFL con parità `6/6` `nk-gate` |

## 2. Guardie Anti-Bias, Dual-Track RSI e Split `_internal/`

Entrambi gli auditor (`NK-RSI-Auditor`, `NK-Security-DAST-Auditor`) applicano `4` guardie Anti-Bias prima di ogni verdetto:
1. **`EVIDENCE-FIRST`:** Leggono `gt14_evidence_pack.json` (dopo `strip_l3_persuasive_narrative`) e il quadruplo lock `SHA-256` dentro `<passive_data_context>`.
2. **`MANDATORY FALSIFICATION`:** Formulano almeno `2` ipotesi falsificabili `file:line`.
3. **`ANTI-CHECKLIST THEATER`:** Trattano `UNMEASURED`, `NaN`, `Inf` o `dry_run` come `FAIL`.
4. **`FAIL-CLOSED E MINORITY-VETO`:** Applicano quorum cieco in `Mode A` ed emettono `gaming_penalty: -10.000` su test-gaming.

L'indicizzazione `O(1)` (`scripts/_internal/nk_registry_indexer/`) usa moduli split entro `350` LOC:
1. **`hygiene_filter.py` e `hygiene_paths.py`:** Filtrano keyword lunghe oltre `32` caratteri preservando le chiavi di dominio.
2. **`taxonomy.py`:** Definisce `SKILL_PRIMARY_SCRIPTS` e `SCRIPT_SKILL_MAP` includendo `tensor_rsi.py` e `nk_sovereign_mcp.py`.
3. **`shards.py`, `shards_helpers.py` e `shards_rehydrate.py`:** Mantengono tutti i `7` shard sotto `4.700` B con reidratazione trasparente.
4. **`lookup.py` e `lookup_helpers.py`:** Risolvono sub-agenti `DOM-04`, mapping script verso skill e lookup sanitizzato.
5. **`manifest_builder.py`:** Emette intestazione STE100 (`5` domini, `7` shard, `11` skill) in `SKILL_INDEX.md`.

## 3. Facciate, Moduli e Protocollo `Dual-Execution` `GT-14` (`<= 350` LOC)

| ID | Modulo Python (`scripts/`) | Facciata / `_internal/` | Funzioni Critiche |
| :--- | :--- | :--- | :--- |
| `M-01` | `scripts/ast_guard_validator.py` | `_internal/ast_guard_validator/` | SAST AST (`0` violazioni), `--quality-diff`, `test_anti_megatest_rules` |
| `M-02` | `scripts/rsi_convergence_engine.py` | `_internal/rsi_convergence_engine/` | `cli.py`, `engine.py`, `ecosystem_verify` (`q_v2 >= 100.0`), `report_signing` HMAC |
| `M-03` | `scripts/dast_sandbox_runner.py` | `_internal/dast_sandbox_runner/` | Sharding parallelo, `e2e_and_audit`, `fe_shadow`, `staging_overlay_mirror` |
| `M-04` | `scripts/oracle_evaluator_l3.py` | `_internal/oracle_evaluator_l3/` | Verifica `6` Gate CRV, floor CI `>= 86.0%` combined e `>= 82.0%` true branch |
| `M-05` | `scripts/sbfl_pytest_bridge.py` | `_internal/sbfl_pytest_bridge/` | Spettri Ochiai `--collect-pass-coverage` e `--hybrid-fl` sotto `80` token |
| `M-06` | `scripts/nk_transcript_tools.py` | `_internal/nk_transcript_tools/` | `lint-ste100`, `report-conflict`, grounding, `4` lock `SHA-256` e `transcript_scan.py` |

1. L'Orchestratore esegue `scripts/rsi_convergence_engine.py --emit-gt14-bundle --with-dast` salvando in `nk_diagnostics/`.
2. `NK-RSI-Auditor` e `NK-Security-DAST-Auditor` leggono il bundle via `read_file` ed emettono verdetti sotto `1.800` caratteri.
3. Riferimenti shard: [DOM-04.json](../shards/DOM-04.json) e [00_GENOME_INDEX.md](../00_GENOME_INDEX.md).
