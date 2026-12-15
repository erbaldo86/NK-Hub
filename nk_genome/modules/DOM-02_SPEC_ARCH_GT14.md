# DOM-02: Specifica, Architettura, ADR e Confine GT-14 (`v1.0.0-Generation`)

## 1. Perimetro e Obiettivo `DOM-02` (`1.0.0-Generation`, `ADR-0008`, `ADR-0011`)

Il dominio `DOM-02` governa discovery `Mode D`, ideazione `SCAMPER`, architettura backend/UI, `Pentad 4+1`, `Dual-Track ADR`, mappa AST e controllo `GT-14`.
La separazione netta tra specifica in staging (`NK-Specifier-Agent`) e audit read-only (`NK-RSI-Auditor` in `DOM-04`) mantiene chiuso il difetto `CRIT-01`.
Il catalogo consolidato usa `6` skill canoniche, `5` nodi `[0]..[4]` e `4` agenti foglia `Single-SSOT` nel plugin `nk-gate`.

| ID | Asset `DOM-02` | Tipo | Perimetro `1.0.0-Generation` |
| :--- | :--- | :--- | :--- |
| `S-01` | `NK-System-Architect` | Skill (`[0]`) | Discovery `Mode D`, `SCAMPER`, `Pentad Sovrana 4+1`, UX/UI `8px/HSL`, DAG di Kahn, OpenAPI `3.0` e `Dual-Track ADR` |
| `S-02` | `NK-Specifier-Agent` | Agente Writer | Confina scritture a `.staging/lanes/<lane_id>/nk_genome/` e `DECISIONS.md` (`Online/` RO, zero MCP) |

## 2. Enforcement `GT-14`, `CRIT-01` e Isolamento `NK Proget`

1. **Audit Read-Only (`GT-14`):** `NK-RSI-Auditor` (`DOM-04`) valida contratti `L0`, report `--preflight conflicts|waves` e `DECISIONS.md` tramite `read_file` e `send_message`.
2. **`NK-Specifier-Agent` (`Writer`):** Aggiorna `.staging/lanes/<lane_id>/nk_genome/` senza `run_command`, `search_web`, `generate_image` o `mcp_*`.
3. **Chiusura `CRIT-01`:** Tutti i `4` agenti foglia disabilitano `enable_mcp_tools: false` e `enable_subagent_tools: false`.
4. **Bundle unico `GT-14`:** `scripts/rsi_convergence_engine.py --emit-gt14-bundle --with-dast` genera l'evidenza per gli auditor.
5. **Isolamento `NK Proget/Locale/` e `Online/` RO:** Le nuove app nascono su NTFS `C:\Antigravity\NK Proget\Locale\<Nome>\` bloccando `NK Proget/Online/`.

## 3. Moduli Python `DOM-02`

| ID | Modulo Python | Funzione / `_internal/` | Ruolo Operativo |
| :--- | :--- | :--- | :--- |
| `P-01` | `scripts/ast_guard_validator.py --repo-map` | `_internal/ast_repo_mapper/` (`<= 600` LOC) | Mappa `.py`, `.ts`, `.sql`, `.prisma` e `.staging/lanes/` in STE100 |
| `P-02` | `scripts/nk_session_bootstrap.py --scaffold-external` | `external_project_scaffolder/` (`<= 600` LOC) | Crea app `--template python\|node-ts\|fullstack` con `nk_project.json` bloccando `Online/` |
| `P-03` | `scripts/nk_session_bootstrap.py --probe-env` | `probe_environment` | Espone probe deterministico librerie e runtime |

## 4. Criteri di Verifica `DOM-02`

1. `NK-Specifier-Agent` opera senza `mcp_*` o `subagent_*`; la verifica indipendente resta in capo a `NK-RSI-Auditor` RO.
2. `ast_guard_validator.py --repo-map --snapshot-out` copre `scripts/`, `_internal/` e `schemas/` con zero violazioni STE100.
3. `nk_session_bootstrap.py --scaffold-external` rifiuta ogni target sotto `NK Proget/Online/`.
4. I dettagli completi di skill e moduli risiedono in [DOM-02.json](../shards/DOM-02.json) e [00_GENOME_INDEX.md](../00_GENOME_INDEX.md).
