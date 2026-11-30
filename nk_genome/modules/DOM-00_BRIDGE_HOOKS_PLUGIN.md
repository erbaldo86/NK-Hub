# DOM-00: Bridge Root, Plugin, Hook e Regole di Sistema (`v1.0.0-Generation`)

## 1. Perimetro e Stato `DOM-00`

Il dominio `DOM-00` governa bootstrap zero-discovery, plugin `nk-gate`, hook runtime e regole anti-crash (`NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`).
I path operativi risiedono in `../00_GENOME_INDEX.md`, `../shards/DOM-00.json` e `../../.agents/plugins/nk-gate/`.
La cura `.agents/` riduce il peso del `22.37%` preservando la parità `6/6` sui manifesti agente.

| ID | Componente Reale | Percorso Canonico | Funzione Chiave |
| :--- | :--- | :--- | :--- |
| `B-01` | Bridge Root | `../../../.agents/AGENTS.md` | Instrada verso `NK_Hub` con `[RULE-00.4]` e `[RULE-00.5]` |
| `B-02` | Manifest Root | `../../../.agents/plugins.json`, `../../../.agents/skills.json` | Montano `nk-gate` e il catalogo `11` skill JIT |
| `B-03` | Costituzione Hub | `../../.agents/AGENTS.md` | Regole `[RULE-00]`..`[RULE-S-OMEGA-MCP]` snellite (`-22.37%`) |
| `B-04` | Guardie Windows (SSOT) | `../../.agents/plugins/nk-gate/rules/AGENTS.md` | Regole I/O Windows, `[RULE-WIN32-ISOLATED-PYTEST]` e fast-path `TIER_A` |
| `B-05` | Plugin Hook & Mount | `../../.agents/plugins/nk-gate/` | Parità `6/6` sub-agenti foglia e `mcp_config.json` `-I -S` |
| `B-06` | Hook Runtime | `../../.agents/plugins/nk-gate/hooks.json` | Esegue `5` hook con `python -S -B -u` senza `site-packages` |

## 2. Hardening Hook (`nk_hook_gate.py`, `cli_dispatch.py`, `ast_alias_guard.py`)

Tutti gli hook in `.agents/plugins/nk-gate/hooks.json` usano `python -S -B -u` con lazy loading CLI.

| ID | Modulo Python (`scripts/`) | Facciata / `_internal/` | Garanzia Operativa |
| :--- | :--- | :--- | :--- |
| `H-01` | `scripts/nk_hook_gate.py` | `_internal/nk_hook_gate/` (`<= 350` LOC) | Lazy CLI, `cli_dispatch.py`, `write_gate.py`, `stop_evidence_cli.py`, `turbo_policy_guard.py` |
| `H-02` | `scripts/_internal/nk_hook_gate/ast_alias_guard.py` | Modulo foglia `pure stdlib -S` | Rileva alias AST, `ast_sink_guard`, `symtab` ed env tamper |
| `H-03` | `scripts/_internal/nk_hook_gate/command_context.py` | Contesto lessicale `-S` | Rileva quote sbilanciate, ambiguità PowerShell o POSIX e profondità |
| `H-04` | `scripts/_internal/nk_hook_gate/guard_helpers_v4.py` | `ast_inline_guard.py` + `integrity_anchor_sync.py` | Filtra `$env:`, citazioni CLI, ownership corsie e `constants_shell_patterns` |
| `H-05` | `scripts/nk_acs_fastguard.py` | `_internal/nk_acs_fastguard/` (`<= 350` LOC) | `z2_and_l0.py`, `anchor_reader.py`, `l0_gate` HMAC e `deferred_z2` |

Vincoli operativi attivi per `DOM-00`:
1. **Guard `PreToolUse`:** `nk_hook_gate.py` blocca redirezioni non quotate, mutazioni fuori `.staging/` e `call_mcp_tool` di scrittura fuori da `DOM-01`. Solo `DOM-01` invoca `nk-sovereign-mcp` (`-I -S -B -u`).
2. **Analisi Alias e `CommandContext` (`-S`):** `ast_alias_guard.py` e `command_context.py` tracciano import, `symtab` e quote duali.
3. **Re-Trigger L0 e `l0_gate` Firmato:** `[RULE-00.6]` richiede `--meta-prompt-gate` e verifica HMAC su `l0_gate_<cid>.json`.
4. **Cap `Stop` Disaccoppiato:** `stop_evidence_cli.py` separa retry evidenze da coda autonoma con latch `deferred_z2` per-conversazione.
5. **Onboarding a `16` Shortcut:** `[RULE-00.5]` riconosce `8` trigger legacy e `8` trigger `Generation` in singolo passaggio.

## 3. Flusso Single-Gate e Criteri di Verifica

```text
Prompt / Comando --> Hook (python -S -B -u) --> nk_acs_fastguard + nk_hook_gate (lazy CLI)
                 --> PreToolUse Guard       --> command_context + ast_alias_guard + turbo_policy_guard
                 --> VibeSprintRouter       --> Single-Gate Mode D o 16 shortcut avvio
```

1. Il plugin `nk-gate` espone `6/6` sub-agenti in `agents/*.md` verificati da `nk_registry_indexer.py --verify`.
2. Tutti i `5` hook girano sotto `python -S -B -u` con stdlib pura e sottomoduli `<= 350` LOC.
3. Puntatore dati: [DOM-00.json](../shards/DOM-00.json) e [00_GENOME_INDEX.md](../00_GENOME_INDEX.md).
