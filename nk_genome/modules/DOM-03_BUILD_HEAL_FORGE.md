# DOM-03: Build, Fast-Healing, Runtime e Forge STE-100 (`1.0.0-Generation`)

## 1. Perimetro e Asset `DOM-03` (`ADR-0064..0068`)

Il dominio `DOM-03` gestisce sviluppo chirurgico in `.staging/lanes/<lane_id>/`, UI React/TypeScript, `NK-CodeShape-v4.0`, runtime Windows e Fast-Healing.
`NK-Builder-Agent` opera confinato in `.staging/lanes/<lane_id>/` con `Write-Lite` Fase 2 e zero `MagicMock`.

| ID | Asset `DOM-03` | Tipo | Ruolo Operativo |
| :--- | :--- | :--- | :--- |
| `C-01` | `NK-Python-Async-Builder` | Skill (`[1]`) | Backend Python async, Pydantic `v2`, SQLite WAL, UI React/TS, refactor Karpathy e `NK-CodeShape-v4.0` |
| `C-02` | `NK-Builder-Agent` | Agente Nativo | Esegue codice, rules/skill STE-100 e test diretti su NTFS locale (`win32_io_and_testing.md`) |

## 2. Envelope `NK-CodeShape-v4.0` e Topologia Aciclica (`0` SCC)

I `317` moduli produzione (`23` pacchetti `_internal/`) rispettano il DAG (`ADR-0066/0067`) e `0` SCC:

1. **Single-Envelope `control-plane`:** `<= 750` righe `ruff(100)`, `<= 42` KB (soft `450` SLOC), `CogC <= 15`, `CC <= 10/15`, `Nest <= 4`, `Params <= 6/8`.
2. **Role Bands `app-repo`:** `Router` (`450/28KB`), `Service` (`600/36KB`), `Repo/Domain` (`600/44KB`), `Declarative` (`800-1000/44KB` AST-verified), `Test` (`400/600/44KB`).
3. **Igiene Modulo e Anti-Golfing:** `# [ROLE]`, docstring e `__all__` su ogni modulo di produzione; zero `;`, tab, suite inline o test append-only.
4. **Ratchet Monotonico:** `scripts/_internal/nk_common/code_shape.py --check` confronta contro [arch_baseline.json](../../nk_tracking/arch_baseline.json) senza regressioni.
5. **Test Locali:** usa `python -B -u -m pytest -q --tb=short --no-header --maxfail=3` su NTFS. Riserva `platform_runner.py --pytest-isolated` a CLI esterne.

## 3. Moduli Runtime e Rollback (`DOM-03`)

| ID | Modulo Python (`scripts/`) | Simboli Chiave | Garanzia Operativa |
| :--- | :--- | :--- | :--- |
| `W-01` | `scripts/_internal/nk_common/code_shape.py` | `evaluate_file_shape`, `evaluate_baseline_ratchet` | Checker AST pure stdlib e ratchet `NK-CodeShape-v4.0` |
| `W-02` | `scripts/win32_2pc_engine.py --healing-snapshot` | `HealingSnapshotManager`, `preswap_adr_gate.py` | Snapshot atomico e gate pre-swap `DECISIONS.md` / `TIER_C` |
| `W-03` | `scripts/builder_mutation_gate.py` | `value_matrix.py`, `audit_mode.py` | Mutation testing diff-aware e kill-matrix |
| `W-04` | `scripts/platform_runner.py` | `safe_subprocess_run`, `_internal/platform_runner/` | Compatibilita CLI esterna e cache evidenze |
| `W-05` | `scripts/platform_runner.py --cleanup-dev-servers` | `scan_listening_port_range` | Libera porte orfane in `NK Proget/Locale/` ignorando `Online/` |

Dettagli shard e flag CLI risiedono in [DOM-03.json](../shards/DOM-03.json) e [00_GENOME_INDEX.md](../00_GENOME_INDEX.md).
