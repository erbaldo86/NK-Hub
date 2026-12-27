# DOM-02: Specifica, Architettura, ADR e Confine GT-14 (`1.0.0-Generation`)

## 1. Perimetro e Obiettivo `DOM-02` (`ADR-0064..0068`)

Il dominio `DOM-02` governa discovery `Mode D`, ideazione `SCAMPER`, architettura backend/UI, `Pentad 4+1`, `Dual-Track ADR`, mappa AST e controllo `GT-14`.
La separazione tra specifica in staging (`NK-Specifier-Agent`) e audit in sola lettura (`NK-RSI-Auditor` in `DOM-04`) preserva chiuso `CRIT-01`.
Il catalogo consolidato usa `6` skill canoniche, `5` nodi `[0]..[4]` e `4` agenti foglia `Single-SSOT` nel plugin `nk-gate`.

| ID | Asset `DOM-02` | Tipo | Perimetro `1.0.0-Generation` |
| :--- | :--- | :--- | :--- |
| `S-01` | `NK-System-Architect` | Skill (`[0]`) | `SCAMPER`, `Pentad 4+1`, UX/UI `8px/HSL`, OpenAPI `3.0`, Role Bands `NK-CodeShape-v3.1` e `/adr` |
| `S-02` | `NK-Specifier-Agent` | Agente Writer | Confina scritture a `nk_genome/` e `reports_and_briefs/` (zero `run_command`, zero MCP) |

## 2. Enforcement `GT-14`, `CRIT-01` e `NK-CodeShape-v3.1`

1. **Audit Read-Only (`GT-14`):** `NK-RSI-Auditor` (`DOM-04`) valida contratti `L0`, bundle `gt14_evidence_pack.json` e `DECISIONS.md` via `read_file` e `send_message`.
2. **Chiusura `CRIT-01`:** tutti i `4` agenti foglia mantengono `enable_mcp_tools: false` e `enable_subagent_tools: false`.
3. **Role Bands `app-repo`:** assegna `Router` (`450/28KB`), `Service` (`600/36KB`), `Repo/Domain` (`600/44KB`), `Declarative` (`800-1000/44KB`) o `Test` (`400/600/44KB`).
4. **Envelope `control-plane`:** ogni nuovo modulo `NK_Hub` rispetta `<= 750` righe `ruff(100)`, `<= 42` KB, `0` SCC, `# [ROLE]`, docstring e `__all__`.
5. **Isolamento `NK Proget`:** le nuove app nascono in `C:\Antigravity\NK Proget\Locale\<Nome>\`; `NK Proget/Online/` resta in sola lettura.

## 3. Moduli Python `DOM-02`

| ID | Modulo Python | Pacchetto `_internal/` | Ruolo Operativo |
| :--- | :--- | :--- | :--- |
| `P-01` | `scripts/ast_guard_validator.py --repo-map` | `_internal/ast_repo_mapper/` (`L1`) | Mappa `.py`, `.ts`, `.sql`, `.prisma` in STE-100 |
| `P-02` | `scripts/nk_session_bootstrap.py --scaffold-external` | `_internal/external_project_scaffolder/` (`L1`) | Crea app `python`, `node-ts` o `fullstack` con `ruff.toml` e `tools/nk_code_shape.py` |
| `P-03` | `scripts/adr_engine.py --verify --check-invariants` | `_internal/adr_engine/` (`L0`) | Verifica catena `64-hex` e invarianti AST zero-exec (`ADR-0064..0068`) |

## 4. Criteri di Verifica `DOM-02`

1. `NK-Specifier-Agent` non esegue `run_command` ne tool esterni; il controllo indipendente resta a `NK-RSI-Auditor`.
2. `ast_guard_validator.py --repo-map` copre `scripts/`, `_internal/` e `schemas/` senza link rotti.
3. I dettagli completi risiedono in [DOM-02.json](../shards/DOM-02.json), [MODULE_INDEX.md](../../MODULE_INDEX.md) e [00_GENOME_INDEX.md](../00_GENOME_INDEX.md).
