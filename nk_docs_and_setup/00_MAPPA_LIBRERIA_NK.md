# Mappa Ufficiale della Libreria `NK Hub` (`v2.0.3` / `Core ABI 1.0.0-Generation`)

> **Ambito:** mappa architetturale per **`NK Hub v2.0.3`** (`S-OMEGA v2.0`, `Grid-7` Lean Kernel, Certificazione Ibrida `Layer-1` + `Layer-2`, clean-room `/validate` `TAS v7`).  
> **Milestone Anchor ID:** `NK-HUB-2.0.3-Hardening-And-Opt-Tail` (+ `NK-HUB-CI-FIX-R8`, HEAD `fe9bf9d`)  
> **Core Engine ABI:** `1.0.0-Generation`  
> **Profili Modello (`2`):** `generation` (attivo), `standard` (supportato/legacy)  
> **Documenti Collegati:** **[Vetrina IT](../README.it.md)** | **[Root EN](../README.md)** | **[Guida Installazione](GUIDA_INSTALLAZIONE.md)** | **[Patch Notes](../nk_genome/PATCH_NOTES.md)**

---

## 1. Isolamento Fisico Multi-Radice (`[RULE-PROJECT-ISOLATION]`)

Il workspace separa il bridge IDE, il motore sovrano e le applicazioni utente:

```text
<workspace>/ (es. C:\Antigravity\)
├── NK Proget/
│   ├── Locale/<Nome>/       # App utente (.staging/ + promozione 2PC)
│   └── Online/<Nome>/       # Mirror sola lettura (bloccato da gate)
├── .agents/                 # Bridge (AGENTS, plugins, skills.json)
└── NK_Hub/                  # Libreria (Core ABI 1.0.0-Generation)
    ├── .agents/             # Costituzione, 2 rules, 4 agenti, 6 skill
    ├── .github/             # Presentazione GitHub e workflow ci.yml
    ├── .staging/            # Sandbox e corsie .staging/lanes/<id>/
    ├── docs/assets/         # Hero, terminale L0 e diagrammi SVG
    ├── nk_docs_and_setup/   # Guide, mirror README, installer, runbook
    ├── nk_genome/           # Genoma 3-Tier, Pentad 4+1, validator/
    ├── nk_tracking/         # Schema v4.3, 3 lock SHA-256, baseline
    ├── scripts/             # 24 indicizzati, 229 .py (<= 600 LOC)
    └── tests/               # Grid-7 (57 file, 62 .py, 1.208 PASS)
```

`NK Proget/Locale/` ospita le app attive con corsie `.staging/lanes/<lane_id>/`.
`NK Proget/Online/` resta un mirror read-only bloccato da `nk_hook_gate.py` e `win32_2pc_engine.py`.
[`.gitignore`](../.gitignore) esclude `nk_diagnostics/` e `nk_tracking/tensor_sessions/`.

---

## 2. Dettaglio delle Cartelle di `NK_Hub/`

### 2.1 `.agents/`: Costituzione, Regole, `nk-gate`, `4` Agenti, `6` Skill e `5` Workflow
* **[AGENTS.md](../.agents/AGENTS.md):** costituzione compatta per `S-OMEGA v2.0`, `4-Tier`, regimi `R0..R4`, `Write-Lite` Fase 2 e regole `[RULE-*]`.
* **[win32_io_and_testing.md](../.agents/rules/win32_io_and_testing.md) & [rsi_and_sovereign_cli.md](../.agents/rules/rsi_and_sovereign_cli.md):** regole I/O Windows, SQLite WAL, `pytest` NVMe e CLI verificate.
* **[plugins.json](../.agents/plugins.json), [hooks.json](../.agents/plugins/nk-gate/hooks.json) e [mcp_config.json](../.agents/plugins/nk-gate/mcp_config.json):** plugin `nk-gate` in `-I -S -B -u` e `nk-sovereign-mcp` a `9` tool (`nk_git_push` incluso).
* **I `4` Sub-Agenti `Single-SSOT` (`GT-14`):** bloccano `enable_subagent_tools` ed `enable_mcp_tools`. Solo `DOM-01` invoca `research`, `browser`, `image-generator` e `nk-sovereign-mcp`:
  * **[NK-Specifier-Agent](../.agents/plugins/nk-gate/agents/NK-Specifier-Agent.md)** (`DOM-02`, `write: true`): Discovery, `SCAMPER`, UI `8px/HSL`, DAG Kahn, ADR e `Pentad 4+1`.
  * **[NK-Builder-Agent](../.agents/plugins/nk-gate/agents/NK-Builder-Agent.md)** (`DOM-03`, `write: true`): Python async, UI Next.js e skill in `.staging/lanes/<lane_id>/`.
  * **[NK-RSI-Auditor](../.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md)** (`DOM-04`, **`write: false`**): Audit SAST/DAST/SBFL, `6` gate `CRV`, `opengrep v2.2.0` e Blind Panel (`k >= 2`).
  * **[NK-Scribe-Agent](../.agents/plugins/nk-gate/agents/NK-Scribe-Agent.md)** (`DOM-05`, `write: true`): SSOT `Pentad 4+1`, `repo_map.md`, `PATCH_NOTES.md` e memoria `3-Tier`.
* **`6` Skill Canoniche (`skills/NK-*/SKILL.md`):** [NK-Orchestrator](../.agents/skills/NK-Orchestrator/SKILL.md) e i `5` nodi `[0]..[4]`.
* **`5` Workflow On-Demand (`.agents/workflows/`):** `/swarm`, `/teamwork`, `/adr`, `/rsi` e `/validate` (`TAS v7` stanza pulita RO).

### 2.2 `nk_genome/`: Genoma Sovrano `3-Tier`, Validatore `TAS v7` e Indice `O(1)`
* **[00_GENOME_INDEX.md](../nk_genome/00_GENOME_INDEX.md) (`Tier-0`):** router `O(1)` per `Pentad 4+1`, `PATCH_NOTES.md`, `configs/*` e `3` lock.
* **`Pentad Sovrana 4+1` (`Tier-1` + `Tier-2`):** [idea_canvas.md](../nk_genome/idea_canvas.md), [concept_map.md](../nk_genome/concept_map.md), [structural_tree.md](../nk_genome/structural_tree.md), [implementation_plan.md](../nk_genome/implementation_plan.md) e [repo_map.md](../nk_genome/repo_map.md) con `8` moduli in `nk_genome/modules/`.
* **Validatore Clean-Room (`nk_genome/validator/`):** [CHARTER.md](../nk_genome/validator/CHARTER.md), metriche `M1..M7`, Adversarial Disprover, Executable Prover e `memories.md`.
* **Registro, Config e Cronologia:** [nk_registry_manifest.json](../nk_genome/nk_registry_manifest.json) (`24` script, `6` skill), [SKILL_INDEX.md](../nk_genome/SKILL_INDEX.md), `shards/DOM-00..06.json`, `configs/*` e [PATCH_NOTES.md](../nk_genome/PATCH_NOTES.md).

### 2.3 `nk_tracking/`: Schema `v4.3`, `3` Lock `SHA-256` e `DECISIONS.md`
* **Controllo e Baseline `Schema v4.3`:** [active_context.md](../nk_tracking/active_context.md), [internal_integrity_index.json](../nk_tracking/internal_integrity_index.json), [quality_baseline.json](../nk_tracking/quality_baseline.json) (soglie QBM `>= 92.46% / 86.22% / 90.64%`, `monkeypatch_density 0.4332 <= 0.45`; verifica live su HEAD `fe9bf9d`: **`1,208/1,208`**, **`41.06s`**, **`92.63% / 86.72% / 90.91%`**) e [DECISIONS.md](../DECISIONS.md) (**`ADR-0001..ADR-0057`**, con `ADR-0057` aggiunto in questa promozione).
* **`3` Sigilli `SHA-256` e `lock_refreeze`:** [oracle_lock.json](../nk_tracking/oracle_lock.json) (solo `tests/**` per `ADR-0043`), [oracle_lock_holdout.json](../nk_tracking/oracle_lock_holdout.json) (`oracle_holdout`) e [governance_lock.json](../nk_tracking/governance_lock.json) (`gov-manifest-v2` + `EX-06` `gov-seal-v1`).
* **Autonomia `S-OMEGA v2.0` (`4-Tier`):** `TIER_A`, `TIER_B` (`6` prove), `TIER_C` autonomo (`TIER_ALL`, `9` prove) e `TIER_REDLINE` bloccato.

### 2.4 `scripts/`, `tests/`, `docs/assets/` e `nk_docs_and_setup/`
* **`scripts/` (`24` script indicizzati, `229` file `.py` totali, `0` cicli Tarjan):**
  * Top-level facciate (`20`): `adr_engine.py`, `ast_guard_validator.py`, `builder_mutation_gate.py`, `dast_sandbox_runner.py`, `nk_appsec_doctor.py`, `nk_hook_gate.py`, `nk_janitor.py`, `nk_night_queue.py`, `nk_session_bootstrap.py`, `nk_session_handoff.py`, `nk_sovereign_mcp.py`, `nk_transcript_tools.py`, `nk_verify_engine.py`, `platform_runner.py`, `quality_baseline_manager.py`, `rsi_convergence_engine.py`, `rsi_loop.py`, `tensor_rsi.py`, `vibe_sprint_router.py`, `win32_2pc_engine.py`.
  * Supporto e schemi `L0` (`4`): `_boot.py`, `_hook_inline_helpers.py`, `schemas/nk_ipc_contracts.py`, `schemas/test_grid_contracts.py`.
  * Limiti dimensionali: facciate top-level `<= 600` LOC; moduli `_internal/` `800` warning / `1,200` hard LOC (`ADR-0041`).
  * Split `v2.0.3`: `write_gate_targets.py` (`ADR-0056`), `opengrep_runner.py` + `npm_audit_runner.py` (`ADR-0051`).
* **`tests/` (`Grid-7` Schema `v4.3` — `1,208/1,208 PASS`, `98/98` contratti `C-001..C-098`):** `57` file target (`62` `.py` totali in `tests/`), distribuzione `G0:148, G1:172, G2:280, G3:140, G4:197, G5:127, G6:144` (`p0=13`). CI single-run cross-OS in [ci.yml](../.github/workflows/ci.yml) (`ubuntu-latest <= 110.0s`, `windows-latest <= 120.0s`, NVMe locale `<= 60.0s`).
* **`docs/assets/`:** banner SVG dark/light (`hero-*.svg`), terminale `L0` (`l0-terminal-*.svg`) e diagramma architettura (`arch-*.svg`).
* **`nk_docs_and_setup/`:** [README.md](README.md), [README.it.md](README.it.md), [GUIDA_INSTALLAZIONE.md](GUIDA_INSTALLAZIONE.md), [00_MAPPA_LIBRERIA_NK.md](00_MAPPA_LIBRERIA_NK.md), [NIGHT_SHIFT_RUNBOOK.md](NIGHT_SHIFT_RUNBOOK.md), [janitor_cron_template.json](janitor_cron_template.json), [install.ps1](install.ps1), [install.sh](install.sh), [requirements.txt](requirements.txt), [Antigravity.code-workspace](Antigravity.code-workspace), [root_bridge_AGENTS.md](root_bridge_AGENTS.md) e [LICENSE](LICENSE).

---

## 3. Regola d'Oro per l'Utente

1. Non modificare manualmente i file interni di `NK_Hub/.agents/` o `NK_Hub/scripts/` durante una sessione attiva.
2. Apri [`Antigravity.code-workspace`](Antigravity.code-workspace) e avvia la sessione scrivendo `"avvia nk hub"` (o `"avvia generation"`) in chat.
3. Verifica l'ecosistema eseguendo `nk_session_bootstrap.py --preflight check --check-only` e `platform_runner.py --pytest-isolated`.
