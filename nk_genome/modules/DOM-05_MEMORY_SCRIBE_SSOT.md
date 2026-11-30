# DOM-05: Memoria Episodica, Scribe e SSOT (`v1.0.0-Generation`)

## 1. Perimetro e Genoma a `3` Tier (`DOM-05`)

Il dominio `DOM-05` gestisce memoria episodica `3-Tier`, indicizzazione AST, telemetria, `NKHandoffEngine v2` e SSOT (`NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`).
Tutti i contatori live di test, coverage e dimensioni risiedono in [quality_baseline.json](../../nk_tracking/quality_baseline.json).

| ID | Asset `DOM-05` | Ruolo | Funzione Target `v1.0.0-Generation` |
| :--- | :--- | :--- | :--- |
| `S-01` | `NK-Scribe-Memory` | Skill (`[9]`) | Unifica Genoma `3-Tier`, `repo_map.md`, `PATCH_NOTES.md`, `Handoff V2` e memoria RRF |
| `A-01` | `NK-Scribe-Agent` | Agente Nativo | Esegue sync SSOT in `.staging/`, serializzazione `HANDOFF_V2`, ratchet e Git esplicito |
| `T-00` | [00_GENOME_INDEX.md](../00_GENOME_INDEX.md) | `Tier-0` | Router `O(1)` (`<= 950` tok) verso `Pentad Sovrana 4+1` e shard JSON |
| `T-01` | [repo_map.md](../repo_map.md) e `Pentad Sovrana 4+1` | `Tier-1` | Cinque file canonici (`<= 1.100` tok per Canvas, Map, Tree) senza numeri volatili |
| `T-02` | `modules/` e `shards/DOM-00..06.json` | `Tier-2` | Moduli dominio e `7` shard JSON compatti (`<= 4.700` B ciascuno) |

## 2. Moduli Python Reali e Facciate `_internal/` (`<= 350` LOC)

| ID | Modulo Python (`scripts/`) | Facciata / `_internal/` | Responsabilità Principale |
| :--- | :--- | :--- | :--- |
| `M-01` | `scripts/memory_3tier_engine.py` | `_internal/memory_3tier_engine/` | Ricerca `HybridRRFSearchEngine` e `Tier1CoreMemory` (`1.200` tok `generation` o `carbon`) |
| `M-02` | `scripts/nk_registry_indexer.py` | `_internal/nk_registry_indexer/` | `shards.py`, `shards_helpers.py`, `lookup.py`, `lookup_helpers.py` (`<= 350` LOC) |
| `M-03` | `scripts/ast_repo_mapper.py` | `_internal/ast_repo_mapper/` | Snapshot backticked completo (`scripts/`, `_internal/`, `schemas/`) STE100 |
| `M-04` | `scripts/nk_transcript_tools.py` | `_internal/nk_transcript_tools/` | `verify_ste100_compliance`, `verify_report_grounding`, `mcp_receipt_tally` e `4` lock |
| `M-05` | `scripts/quality_baseline_manager.py` | `_internal/quality_baseline_manager/` | `check --check-only` RO, `cas_guard`, `ratchet_helpers` su [quality_baseline.json](../../nk_tracking/quality_baseline.json) |
| `M-06` | `scripts/nk_context_sentry.py` | `_internal/nk_context_sentry/` | Monitoraggio contesto `NKContextSentry` su `saturation_thresholds.json` |
| `M-07` | `scripts/nk_session_handoff.py`, `scripts/nk_compliance_checker.py` | `_internal/nk_session_handoff/` | `HANDOFF_V2`, `lane_isolation`, `ecosystem_helpers`, scanner `NK Proget/Locale/` |
| `M-08` | `scripts/schemas/handoff_contracts.py` | Foglia `L0` & Firewall | `NKHandoffManifestV1`, `NKHandoffEnvelopeV2`, `epistemic_firewall_rules.py` (`AP-12..16`) |

## 3. Protocollo `NK-Scribe-Memory` e Archiviazione `PATCH_NOTES`

1. **Facciate compatibili (`<= 800` tok):** [nk_registry_manifest.json](../nk_registry_manifest.json) e [SKILL_INDEX.md](../SKILL_INDEX.md) restano compatti in `nk_genome/`.
2. **Reidratazione trasparente:** `nk_registry_indexer.py` e `vibe_sprint_router.py` caricano i dettagli dai `7` shard in `nk_genome/shards/`.
3. **Archivio `PATCH_NOTES`:** [PATCH_NOTES.md](../PATCH_NOTES.md) conserva le note da `5.0.0`. Lo storico pre-`5.0.0` risiede in [PATCH_NOTES_PRE_5_0_0.md](../../nk_tracking/archive/PATCH_NOTES_PRE_5_0_0.md).
4. **Riferimenti shard:** [DOM-05.json](../shards/DOM-05.json) e [00_GENOME_INDEX.md](../00_GENOME_INDEX.md).

## 4. Serializzatore `NKHandoffEngine v2` e Ownership `.staging/`

1. **Serializzazione Ecosistema:** `scripts/nk_session_handoff.py --serialize --ecosystem-scan --mode PASSIVE_STANDBY --json` genera `session_handoff_latest.json` e `next_session_prompt.md`.
2. **Contratti `L0` Rigorosi:** `scripts/schemas/handoff_contracts.py` valida `NKHandoffManifestV1` e `NKHandoffEnvelopeV2` (`strict=True, extra="forbid"`).
3. **Epistemic Firewall (`AP-12..16`):** `scripts/_internal/nk_common/epistemic_firewall_rules.py` applica `AP-12`, redige PII e respinge fence aperti.
4. **Ownership Fail-Closed:** I file staged concorrenti restano `EXTERNAL_CONCURRENT`. In ingresso `scripts/nk_session_bootstrap.py --handoff-verify` certifica lo stato live.
