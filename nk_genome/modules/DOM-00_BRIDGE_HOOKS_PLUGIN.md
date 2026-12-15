# DOM-00: Bridge Root, Plugin, Hook e Regole di Sistema (`1.0.0-Generation`)

## 1. Perimetro e Stato `DOM-00`

Il dominio `DOM-00` governa bootstrap zero-discovery su `C:\Antigravity\`, plugin `nk-gate`, hook `hooks.json` e regole Windows (`1.0.0-Generation`, `ADR-0011`, `ADR-0012`).
I path operativi risiedono in `../00_GENOME_INDEX.md`, `../shards/DOM-00.json` e `../../.agents/plugins/nk-gate/`.
La cura `S-OMEGA v2.0` consolida `4` agenti Single-SSOT, `9` tool MCP, `2` profili (`generation`, `standard`) e `.agents/` a `24.5 KB`.

| ID | Componente Reale | Percorso Canonico | Funzione Chiave |
| :--- | :--- | :--- | :--- |
| `B-01` | Bridge Root | `../../../.agents/AGENTS.md` | Instrada verso `NK_Hub` con `[RULE-00.4]` e `[RULE-00.5]` |
| `B-02` | Manifest Root | `../../../.agents/plugins.json`, `../../../.agents/skills.json` | Montano `nk-gate` e il catalogo `6` skill JIT |
| `B-03` | Costituzione Hub | `../../.agents/AGENTS.md` | Regole `S-OMEGA v2.0`, `4-Tier`, `3-Lane` e regimi `R0..R4` |
| `B-04` | Regole Windows NVMe | `../../.agents/rules/win32_io_and_testing.md` | Regole I/O Windows, WAL e `[RULE-WIN32-ISOLATED-PYTEST]` |
| `B-05` | Riferimento CLI | `../../.agents/rules/rsi_and_sovereign_cli.md` | Comandi verificati per `MCP`, `ADR`, `2PC`, `RSI` e `R0..R4` |
| `B-06` | Agenti Single-SSOT | `../../.agents/plugins/nk-gate/agents/*.md` | `4/4` sub-agenti foglia senza duplicati e `mcp_config.json` `9` tool |
| `B-07` | Hook Runtime | `../../.agents/plugins/nk-gate/hooks.json` | Esegue `4` hook (`SessionStart`, `PreToolUse` split `--ro-only`, `PreInvocation`, `Stop`) |

## 2. Hardening Hook (`nk_hook_gate.py`, `--ro-only`, `pre-invocation`, `S-OMEGA v2.0`)

Tutti gli hook in `.agents/plugins/nk-gate/hooks.json` usano `python -I -S -B -u` con fast-path zero-import.

| ID | Modulo Python (`scripts/`) | Facciata / `_internal/` | Garanzia Operativa |
| :--- | :--- | :--- | :--- |
| `H-01` | `scripts/nk_hook_gate.py` | `_internal/nk_hook_gate/` (`<= 600` LOC) | `pregate_fast.py`, `pregate_stop.py`, `browser_loopback_state.py`, `orchestration_gate.py` |
| `H-02` | `scripts/_internal/nk_hook_gate/ast_alias_guard.py` | Modulo foglia `pure stdlib -S` | Rileva alias AST, `ast_sink_guard`, `symtab` ed env tamper |
| `H-03` | `scripts/_internal/nk_hook_gate/shell_tokenize.py` | Contesto lessicale `-S` | Rileva quote sbilanciate, ambiguità PowerShell o POSIX e `Select-String` |
| `H-04` | `scripts/_internal/nk_hook_gate/turbo_policy_guard.py` | Guardia shell e `git push` | Blocca `git push`, wrapper `env`/`bash`, `git config` ed `holdout` |
| `H-05` | `scripts/nk_hook_gate.py pre-invocation` | `_internal/nk_hook_gate/pre_invocation*.py` | `compaction_epoch`, `pre_invocation_l0.py`, `l0_gate` HMAC (`C7`) e `PAUSED_COMPACT` |

Vincoli operativi attivi per `DOM-00`:
1. **Guard `PreToolUse` & Fast-Path `<80ms`:** `nk_hook_gate.py` applica fast-path RO `<80ms` su `NK_Hub/`. Usa sandbox loopback HMAC `600s` (blocco `5387`/CDP/esterni).
   La guardia blocca inoltre `nk-sovereign-mcp` fuori da `DOM-01` e abilita `Mode D` Q&A in `PreInvocation`.
2. **Regimi `R0..R4` e Mutua Esclusione:** `intent_track_classifier.py` separa `/swarm` (`R3`) da `/teamwork` (`R4` `[skip-interview]`) con `orchestration_gate.py`.
3. **Re-Trigger L0 e `l0_gate` Firmato:** `[RULE-00.6]` richiede `--meta-prompt-gate` e verifica HMAC su `l0_gate_<cid>.json`.
   Per `C7`, gli esiti `ECHO` e `BYPASSED` non emettono grant.
4. **Compact e Ripresa (`S-OMEGA v2.0`):** `stop_evidence.py` sospende in `PAUSED_COMPACT`, applica retry cap `1` (`[UNVERIFIED_CLAIM_STOP_CAP_REACHED]`) e riprende con `/compact -> procedi`.
5. **Onboarding a `16` Shortcut:** `[RULE-00.5]` riconosce `8` trigger legacy e `8` trigger `Generation` in singolo passaggio.

## 3. Flusso Single-Gate e Criteri di Verifica

```text
Prompt / Comando --> Hook (python -I -S -B -u) --> nk_hook_gate.py (pre-invocation / write-gate --ro-only)
                 --> PreToolUse Guard          --> ast_alias_guard + turbo_policy_guard + orchestration_gate
                 --> VibeSprintRouter          --> intent_track_classifier (R0..R4) o 16 shortcut avvio
```

1. Il plugin `nk-gate` espone `4/4` sub-agenti Single-SSOT in `.agents/plugins/nk-gate/agents/*.md` e `5` nodi `[0]..[4]`.
2. Tutti gli hook girano sotto `python -I -S -B -u` con stdlib pura e facciata unica `nk_hook_gate.py`.
3. Puntatore dati: [DOM-00.json](../shards/DOM-00.json) e [00_GENOME_INDEX.md](../00_GENOME_INDEX.md).
