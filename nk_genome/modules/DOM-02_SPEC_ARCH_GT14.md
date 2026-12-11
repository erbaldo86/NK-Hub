# DOM-02: Specifica, Architettura e Confine GT-14 (`v1.0.0-Generation`)

## 1. Perimetro e Obiettivo `DOM-02` (`NK-GEN-10.0.0-W2A-RETIRE-8PKGS`)

Il dominio `DOM-02` governa ideazione, architettura backend, UX/UI di specifica, mappa AST e controllo `GT-14`.
La separazione netta tra lettura (`NK-Arch-Specifier`) e scrittura confinata (`NK-Specifier-Agent`) mantiene chiuso il difetto `CRIT-01`.
La Wave 4 ottimizza le skill e i `6` profili agente preservando la parità `6/6` nel plugin `nk-gate`.

| ID | Asset `DOM-02` | Tipo | Perimetro `v1.0.0-Generation` |
| :--- | :--- | :--- | :--- |
| `S-01` | `NK-Ideator` | Skill (`[0]`) | Ideazione `SCAMPER`, discovery `Mode D` automatico e Turno `1` FSM |
| `S-02` | `NK-System-Architect` | Skill (`[1]`) | `Pentad Sovrana 4+1`, UX/UI `8px/HSL`, DAG di Kahn, OpenAPI `3.0` e Pydantic `v2` |
| `S-03` | `NK-Arch-Specifier` | Agente Read-Only | Foglia `GT-14` con `enable_write_tools: false`, `allowed_write_scopes: []` e zero MCP |
| `S-04` | `NK-Specifier-Agent` | Agente Writer | Confina scritture a `.staging/lanes/<lane_id>/nk_genome/` (`Online/` RO) |

## 2. Enforcement `GT-14`, `CRIT-01` e Isolamento `NK Proget`

1. **`NK-Arch-Specifier` (`RO`):** Analizza architettura, contratti `L0`, report `nk_session_bootstrap.py --preflight conflicts|waves` e DAG tramite `read_file` e `send_message`.
2. **`NK-Specifier-Agent` (`Writer`):** Aggiorna `.staging/lanes/<lane_id>/nk_genome/` senza `run_command`, `search_web`, `generate_image` o `mcp_*`.
3. **Chiusura `CRIT-01`:** Tutti i manifesti di dominio disabilitano `enable_mcp_tools: false` e `enable_subagent_tools: false`.
4. **Bundle unico `GT-14`:** `scripts/rsi_convergence_engine.py --emit-gt14-bundle --with-dast` genera l'evidenza per gli auditor.
5. **Isolamento `NK Proget/Locale/` e `Online/` RO:** Le nuove app nascono in `NK Proget/Locale/<Nome>/` bloccando `NK Proget/Online/`.

## 3. Moduli Python `DOM-02`

| ID | Modulo Python | Funzione / `_internal/` | Ruolo Operativo |
| :--- | :--- | :--- | :--- |
| `P-01` | `scripts/ast_guard_validator.py --repo-map` | `_internal/ast_repo_mapper/` (`<= 600` LOC) | Genera `repo_map.md` completo (`scripts/`, `_internal/`, `schemas/`) STE100 |
| `P-02` | `scripts/nk_session_bootstrap.py --scaffold-external` | `ExternalProjectScaffolder` (`<= 600` LOC) | Crea app in `NK Proget/Locale/<Nome>/` bloccando `NK Proget/Online/` |
| `P-03` | `scripts/nk_session_bootstrap.py --probe-env` | `probe_environment` | Espone probe deterministico librerie e runtime |

## 4. Criteri di Verifica `DOM-02`

1. `NK-Arch-Specifier` mantiene permessi read-only e zero invocazioni shell o MCP.
2. `ast_guard_validator.py --repo-map --snapshot-out` copre `scripts/`, `_internal/` e `schemas/` con zero violazioni STE100.
3. `nk_session_bootstrap.py --scaffold-external` rifiuta ogni target sotto `NK Proget/Online/`.
4. I dettagli completi di skill e moduli risiedono in [DOM-02.json](../shards/DOM-02.json) e [00_GENOME_INDEX.md](../00_GENOME_INDEX.md).