# DOM-05: Memoria Episodica, Scribe e SSOT (`1.0.0-Generation`)

## 1. Perimetro e Genoma a `3` Tier (`DOM-05`)

`DOM-05` gestisce memoria `3-Tier`, `ADR-0001..0068` (`DECISIONS.md`), indicizzazione AST, Schema `5.0`, `NKHandoffEngine v2` e SSOT.
I contatori live di test e Diff-Coverage (`>= 80%` linea / `>= 75%` branch, `100%` pass, `0` SAST critici) risiedono in [quality_baseline.json](../../nk_tracking/quality_baseline.json).

| ID | Asset `DOM-05` | Ruolo | Funzione Target `1.0.0-Generation` |
| :--- | :--- | :--- | :--- |
| `S-01` | `NK-Scribe-Memory` | Skill (`[4]`) | Genoma `3-Tier`, catena ADR (`DECISIONS.md`), `repo_map.md`, `PATCH_NOTES.md`, handoff e memoria RRF |
| `A-01` | `NK-Scribe-Agent` | Agente Nativo | Aggiorna `nk_genome/`, `nk_docs_and_setup/`, `nk_tracking/` e `DECISIONS.md` in staging |
| `T-00` | [00_GENOME_INDEX.md](../00_GENOME_INDEX.md) | `Tier-0` | Router `O(1)` (`<= 950` tok) verso `Pentad 4+1`, `DECISIONS.md` e shard JSON |
| `T-01` | [repo_map.md](../repo_map.md) e `Pentad 4+1` | `Tier-1` | File canonici compatti per visione, mappa, albero e piano |
| `T-02` | `modules/` e `shards/DOM-00..06.json` | `Tier-2` | Moduli dominio e `7` shard JSON compatti (`<= 4.700` B) |

## 2. Moduli Python Reali e Facciate `_internal/` (`<= 750` Righe)

| ID | Modulo Python (`scripts/`) | Facciata / `_internal/` | Responsabilita Principale |
| :--- | :--- | :--- | :--- |
| `M-01` | `scripts/nk_session_handoff.py --memory` | `_internal/memory_3tier_engine/` (`L3`) | Ricerca `HybridRRFSearchEngine` e capsula handoff canonica `nk_tracking/handoff/handoff_capsule.json` |
| `M-02` | `scripts/nk_session_handoff.py` | `_internal/nk_session_handoff/` (`L3`) | `registry_core.py`, `registry_shards.py`, `registry_taxonomy.py` e `--sync-registry` / `--verify-registry` |
| `M-03` | `scripts/ast_guard_validator.py --repo-map` | `_internal/ast_repo_mapper/` (`L1`) | Snapshot completo (`scripts/`, `_internal/`, `schemas/`) in STE-100 |
| `M-04` | `scripts/nk_transcript_tools.py` | `_internal/nk_transcript_tools/` (`L1`) | `verify_ste100_compliance`, grounding e `3` lock SHA-256 |
| `M-05` | `scripts/quality_baseline_manager.py` | `_internal/quality_baseline_manager/` (`L2`) | Gestore Schema `5.0` (`--check-only` RO, Diff-Coverage `80%/75%`) |
| `M-06` | `scripts/nk_janitor.py` | `_internal/nk_janitor/` (`L3`) | Igiene ciclica workspace (`--dry-run`, `--quarantine`, `--restore`, `--purge`) |
| `M-07` | `scripts/schemas/test_grid_contracts.py` | Foglia `L0` | Contratti Pydantic `strict=True, extra="forbid"` per catalogo e handoff |

## 3. Protocollo `NK-Scribe-Memory` e Archiviazione `PATCH_NOTES`

1. **Manifesto e Indici (`<= 3.150` B):** [nk_registry_manifest.json](../nk_registry_manifest.json) e [SKILL_INDEX.md](../SKILL_INDEX.md) indicizzano `6` skill, `4` agenti e `23` script.
2. **Indice Moduli e ADR:** [MODULE_INDEX.md](../../MODULE_INDEX.md) copre `317` moduli produzione (`23` pacchetti `_internal/`) e [ADR_ACTIVE_INDEX.md](../../ADR_ACTIVE_INDEX.md) riassume `DECISIONS.md` (`ADR-0001..0068`).
3. **Archivio `PATCH_NOTES`:** [PATCH_NOTES.md](../PATCH_NOTES.md) conserva le note attive; lo storico pre-`5.0.0` risiede in [PATCH_NOTES_PRE_5_0_0.md](../../nk_tracking/archive/PATCH_NOTES_PRE_5_0_0.md).
4. **Riferimenti shard:** [DOM-05.json](../shards/DOM-05.json) e [00_GENOME_INDEX.md](../00_GENOME_INDEX.md).

## 4. Serializzatore Handoff e Ownership `.staging/`

1. **Serializzazione:** `scripts/nk_session_handoff.py --serialize --ecosystem-scan --json` aggiorna `session_handoff_latest.json` e `next_session_prompt.md`.
2. **Verifica Ingresso:** `scripts/nk_session_bootstrap.py --handoff-verify` certifica hash live e stato `.staging/`.
3. **Firewall Epistemico:** `scripts/_internal/nk_common/epistemic_firewall_rules.py` sanitizza payload non fidati prima dell'ingestione.
