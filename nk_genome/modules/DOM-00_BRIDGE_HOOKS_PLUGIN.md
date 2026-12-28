# DOM-00: Bridge Root, Plugin, Hook e Regole di Sistema (`1.0.0-Generation`)

## 1. Perimetro e Stato `DOM-00`

Il dominio `DOM-00` governa bootstrap zero-discovery su `C:\Antigravity\`, plugin `nk-gate`, hook `hooks.json` e regole (`1.0.0-Generation`, `ADR-0064..0068`).
I path operativi risiedono in [00_GENOME_INDEX.md](../00_GENOME_INDEX.md), [DOM-00.json](../shards/DOM-00.json) e `../../.agents/plugins/nk-gate/`.
La configurazione `LeanCore v5.1` consolida `4` agenti Single-SSOT, `2` profili (`generation`, `standard`), MCP disabilitato (`mcpServers: {}`) e `NK-CodeShape-v4.0`.

| ID | Componente Reale | Percorso Canonico | Funzione Chiave |
| :--- | :--- | :--- | :--- |
| `B-01` | Bridge Root | `../../../.agents/AGENTS.md` | Instrada verso `NK_Hub` e rispecchia `nk_docs_and_setup/root_bridge_AGENTS.md` |
| `B-02` | Manifest Root | `../../../.agents/plugins.json`, `../../../.agents/skills.json` | Montano `nk-gate` e il catalogo di `6` skill JIT |
| `B-03` | Costituzione Hub | `../../.agents/AGENTS.md` | Regole `LeanCore v5.1`, `[RULE-PLAIN-IT]`, `[RULE-CODE-SHAPE]` e Schema `5.0` |
| `B-04` | Regole Code Shape | `../../.agents/rules/code_shape_and_hygiene.md` | Standard `NK-CodeShape-v4.0` tri-profile (`control-plane`, `app-repo-fullstack`, `generic`) |
| `B-05` | Regole Windows NTFS | `../../.agents/rules/win32_io_and_testing.md` | Regole I/O Windows, WAL retry e `pytest` diretto su NTFS locale |
| `B-06` | Riferimento CLI | `../../.agents/rules/rsi_and_sovereign_cli.md` | Comandi verificati per `ADR`, `RSI`, `AppSec` e `nk_verify_engine.py` |
| `B-07` | Agenti Single-SSOT | `../../.agents/plugins/nk-gate/agents/*.md` | `4/4` sub-agenti foglia senza duplicati e `mcp_config.json` disabilitato |
| `B-08` | Hook Runtime | `../../.agents/plugins/nk-gate/hooks.json` | Esegue `2` hook (`PreToolUse` `write-gate` e `PostToolUse` `post-tool-use` advisory) |

## 2. Hardening Hook (`nk_hook_gate.py`, `PreToolUse`, `PostToolUse`)

Entrambi gli hook in `.agents/plugins/nk-gate/hooks.json` eseguono `python -I -S -B -u` in stdlib pura (`L1`).

| ID | Modulo Python (`scripts/`) | Facciata / `_internal/` | Garanzia Operativa |
| :--- | :--- | :--- | :--- |
| `H-01` | `scripts/nk_hook_gate.py` | `_internal/nk_hook_gate/` (`<= 750` righe) | Dispatcher `write-gate`, `post-tool-use`, `pre-invocation`, `session-start`, `stop-evidence` |
| `H-02` | `scripts/_internal/nk_hook_gate/ast_alias_guard.py` | Modulo foglia pure stdlib `-S` | Rileva alias AST, sink inline ed env tamper |
| `H-03` | `scripts/_internal/nk_hook_gate/shell_tokenize.py` | Contesto lessicale `-S` | Rileva quote sbilanciate e comandi PowerShell o POSIX ambigui |
| `H-04` | `scripts/_internal/nk_hook_gate/turbo_policy_guard.py` | Guardia shell e `git push` | Blocca `git push`, wrapper `env`/`bash` e scritture su `NK Proget/Online/` |
| `H-05` | `scripts/_internal/nk_hook_gate/worker_fence_state.py` | Isolamento `worker-fence/v1` | Confina `write_allow` ed esegue allowlist RO via `worker_fence_ro_allowlist.py` |

Vincoli operativi attivi per `DOM-00`:
1. **`PreToolUse` (`write-gate`):** protegge `NK Proget/Online/`, segreti/env, confini esterni e recinti `worker-fence/v1` (`ADR-0063..0065`).
2. **`PostToolUse` (`post-tool-use` advisory):** fornisce verifiche post-scrittura non bloccanti su file appena modificati (`--event PostToolUse --native-contract`).
3. **Sync Installer:** `install.ps1` e `install.sh` allineano anche `../.agents/workflows/validate.md` e `../.agents/rules/code_shape_and_hygiene.md`.
4. **Onboarding `16` Trigger:** `scripts/_internal/nk_common/catalog.py` riconosce `8` trigger legacy e `8` trigger `Generation` piu `3` alias.

## 3. Flusso Single-Gate e Verifica

```text
Tool Call --> Hook (python -I -S -B -u) --> nk_hook_gate.py (PreToolUse write-gate)
          --> Post-Write Advisory       --> nk_hook_gate.py (PostToolUse post-tool-use)
          --> Worker Fence              --> nk_worker_fence.py + worker_fence_ro_allowlist.py
```

1. Il plugin `nk-gate` espone `4/4` sub-agenti Single-SSOT e `5` nodi `[0]..[4]`.
2. Puntatori dati: [DOM-00.json](../shards/DOM-00.json), [00_GENOME_INDEX.md](../00_GENOME_INDEX.md) e [code_shape_policy.json](../configs/code_shape_policy.json).
