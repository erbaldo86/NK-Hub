# Mappa Ufficiale della Libreria `NK Hub` (`Core ABI 1.0.0-Generation` / `NK-HUB-1.0.0-UNIFIED-RELEASE`)

> **Ambito:** Mappa architetturale per **`NK Hub`** (`S-OMEGA v2.0`, `Grid-7` Lean Kernel, Certificazione Ibrida `Layer-1` + `Layer-2`).  
> **Milestone Anchor ID:** `NK-HUB-1.0.0-UNIFIED-RELEASE`  
> **Core Engine ABI:** `1.0.0-Generation`  
> **Profili Modello (`2`):** `generation` (attivo), `standard` (supportato/legacy)  
> **Documenti Collegati:** **[Manuale Italiano](README.it.md)** | **[English Manual](README.md)** | **[Guida Installazione ZIP](GUIDA_INSTALLAZIONE.md)** | **[Patch Notes](../nk_genome/PATCH_NOTES.md)**

---

## 1. Isolamento Fisico Multi-Radice (`[RULE-PROJECT-ISOLATION]`)

L'archivio [`NK_Hub_OneClick_Package.zip`](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip) e il workspace separano bridge, motore e applicazioni utente:

```text
Root Workspace Padre (es. C:\Antigravity\)
├── NK Proget/
│   ├── Locale/<Nome>/                <-- [PROGETTI UTENTE] App locali sviluppate in .staging/ via 2PC
│   └── Online/<Nome>/                <-- [MIRROR SOLA LETTURA] Mirror di rilascio bloccato in scrittura
├── .agents/                          <-- [BRIDGE] Scoperta immediata Zero-Discovery (AGENTS.md, plugins.json, skills.json)
└── NK_Hub/                           <-- [LIBRERIA SOVRANA] NK Hub (Core ABI 1.0.0-Generation)
    ├── .agents/                      <-- Costituzione, rules/ (2), 4 Agenti Single-SSOT in nk-gate, 6 Skill
    ├── .github/                      <-- Presentazione GitHub e CI cross-OS
    ├── .staging/                     <-- Sandbox transazionale e corsie isolate (.staging/lanes/<lane_id>/)
    ├── nk_docs_and_setup/            <-- 11 file: manuali, mappa, installer 1-Click, workspace, LICENSE e ZIP
    ├── nk_genome/                    <-- 00_GENOME_INDEX, Pentad 4+1, SKILL_INDEX, configs/, shards/, PATCH_NOTES
    ├── nk_tracking/                  <-- Schema v4.2 (894 test), 3 lock SHA-256, internal_integrity_index, 3-Tier, archive/
    ├── scripts/                      <-- 16 facciate CLI + _boot.py + __init__.py (18 top-level), 3 schemas/ + _internal/ (203 .py <= 600 LOC)
    └── tests/                        <-- Suite Grid-7 Lean Kernel (57 .py, G0..G6, 894 test, 95 contratti) + stress/ + fakes/
```

`NK Proget/Locale/` ospita le app attive con corsie `.staging/lanes/<lane_id>/`.
`NK Proget/Online/` funge da mirror read-only bloccato da `nk_hook_gate.py` e `win32_2pc_engine.py`.
Il file [`.gitignore`](../.gitignore) esclude `nk_diagnostics/` e `nk_tracking/tensor_sessions/`.

---

## 2. Dettaglio delle Cartelle di `NK_Hub/`

### 2.1 `.agents/`: Costituzione, Regole, `nk-gate`, `4` Agenti Single-SSOT e `6` Skill
* **[AGENTS.md](../.agents/AGENTS.md):** Costituzione compatta per `S-OMEGA v2.0`, `4-Tier`, regimi `R0..R4` e regole operative `[RULE-*]`.
* **[win32_io_and_testing.md](../.agents/rules/win32_io_and_testing.md) & [rsi_and_sovereign_cli.md](../.agents/rules/rsi_and_sovereign_cli.md):** Regole I/O Windows, SQLite WAL, `pytest` NVMe e comandi CLI verificati.
* **[plugins.json](../.agents/plugins.json), [hooks.json](../.agents/plugins/nk-gate/hooks.json) e [mcp_config.json](../.agents/plugins/nk-gate/mcp_config.json):** Plugin `nk-gate` in `-I -S -B -u` e `nk-sovereign-mcp` a `9` tool (`nk_git_push` incluso).
* **I `4` Sub-Agenti Single-SSOT (`GT-14`):** Disabilitano `enable_subagent_tools` ed `enable_mcp_tools`. Solo `DOM-01` usa `research`, `browser`, `image-generator` e `nk-sovereign-mcp`:
  * **[NK-Specifier-Agent](../.agents/plugins/nk-gate/agents/NK-Specifier-Agent.md)** (`DOM-02`, `write: true`): Discovery, `SCAMPER`, UX/UI `8px/HSL`, DAG Kahn, ADR e `Pentad 4+1`.
  * **[NK-Builder-Agent](../.agents/plugins/nk-gate/agents/NK-Builder-Agent.md)** (`DOM-03`, `write: true`): Backend Python async, UI e skill in `.staging/lanes/<lane_id>/`.
  * **[NK-RSI-Auditor](../.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md)** (`DOM-04`, **`write: false`**): Audit SAST/DAST/SBFL, `6` Gate `CRV`, `q_v2 >= 100.0` e Blind Verifier Panel (`k >= 2`).
  * **[NK-Scribe-Agent](../.agents/plugins/nk-gate/agents/NK-Scribe-Agent.md)** (`DOM-05`, `write: true`): SSOT `Pentad 4+1`, `repo_map.md`, `PATCH_NOTES.md` e memoria `3-Tier`.
* **`skills/NK-*/SKILL.md` (`6` Playbook JIT):** [NK-Orchestrator](../.agents/skills/NK-Orchestrator/SKILL.md) e i `5` nodi `[0]`..`[4]`.

### 2.2 `nk_genome/`: Genoma Sovrano `3-Tier` e Indice `O(1)`
* **[00_GENOME_INDEX.md](../nk_genome/00_GENOME_INDEX.md) (`Tier-0`):** Router `O(1)` per `Pentad 4+1`, `PATCH_NOTES.md`, `configs/*` e `3` lock.
* **`Pentad Sovrana 4+1` (`Tier-1` + `Tier-2`):** [idea_canvas.md](../nk_genome/idea_canvas.md), [concept_map.md](../nk_genome/concept_map.md), [structural_tree.md](../nk_genome/structural_tree.md), [implementation_plan.md](../nk_genome/implementation_plan.md) e [repo_map.md](../nk_genome/repo_map.md) con `8` moduli `nk_genome/modules/`.
* **Registro, Config e Cronologia:** [nk_registry_manifest.json](../nk_genome/nk_registry_manifest.json), [SKILL_INDEX.md](../nk_genome/SKILL_INDEX.md), `shards/DOM-00..06.json` (`0` staging), [saturation_thresholds.json](../nk_genome/configs/saturation_thresholds.json), `configs/tensor_rsi/*` e [PATCH_NOTES.md](../nk_genome/PATCH_NOTES.md).

### 2.3 `nk_tracking/`: Schema v4, `S-OMEGA v2.0`, `3` Lock `SHA-256` e `DECISIONS.md`
* **Controllo e Baseline `Schema v4.2`:** [active_context.md](../nk_tracking/active_context.md), [internal_integrity_index.json](../nk_tracking/internal_integrity_index.json), [quality_baseline.json](../nk_tracking/quality_baseline.json) (`894` test certificati su floor `>= 874` in `[120..1050]`, `pytest_duration_s 38.44s <= 60.0s` / cov `47.34s`, `monkeypatch_density <= 0.50`) e [DECISIONS.md](../DECISIONS.md) (`ADR-0001..ADR-0025`).
* **`3` Sigilli `SHA-256` & `lock_refreeze`:** [oracle_lock.json](../nk_tracking/oracle_lock.json) (include `nk_genome/configs/tensor_rsi/*.json`, esclude i `4` Pentad docs), [oracle_lock_holdout.json](../nk_tracking/oracle_lock_holdout.json) (`"target": "oracle_holdout"`) e [governance_lock.json](../nk_tracking/governance_lock.json) (`gov-manifest-v2` + EX-06 `gov-seal-v1`).
* **Autonomia `S-OMEGA v2.0` (`4-Tier`):** `TIER_A`, `TIER_B` (`6` prove), `TIER_C` autonomo (`TIER_ALL`, `9` prove, canary strict/polyglot, rollback) e `TIER_REDLINE` immutabile.
* **Compact & Regimi:** `/compact -> procedi` gestisce `PAUSED_COMPACT`, `compaction_epoch` e lease `7200s`; `vibe_sprint_router.py` orchestra `R0..R4` (`/swarm`, `/teamwork`).

### 2.4 `scripts/`, `tests/` e `nk_docs_and_setup/`: Motori, Lean Kernel e Setup
* **`scripts/` (`16` Facciate CLI + `_boot.py` + `__init__.py` + `3` `schemas/` + `_internal/` `<= 600` LOC, `203` `.py` totali):**
  * Top-level CLI (`16`): `adr_engine.py`, `ast_guard_validator.py`, `builder_mutation_gate.py`, `dast_sandbox_runner.py`, `nk_appsec_doctor.py`, `nk_hook_gate.py`, `nk_session_bootstrap.py`, `nk_session_handoff.py`, `nk_sovereign_mcp.py`, `nk_transcript_tools.py`, `platform_runner.py`, `quality_baseline_manager.py`, `rsi_convergence_engine.py`, `tensor_rsi.py`, `vibe_sprint_router.py`, `win32_2pc_engine.py` (`+ _boot.py`, `__init__.py`, `schemas/*`).
* **`tests/` (Lean Kernel `Grid-7` `894/894 PASS`, `57` `.py` / `52` moduli):** `G0..G6` su `95/95` contratti (`test_g*_fast.py`, `test_g*_integration.py`, `tests/stress/`, `tests/fakes/sovereign_fakes.py`). CI cross-OS (`verify` + `clean-room-install`) in [ci.yml](../.github/workflows/ci.yml).
* **Isolamento NVMe e TEMP GC:** `platform_runner.py --pytest-isolated` usa `_internal/platform_runner/` su `%TEMP%`; `nk_session_bootstrap.py --preflight gc-drain` gestisce `TEMP` GC a budget.
* **`nk_docs_and_setup/` (`11` File Totali):** Include [00_MAPPA_LIBRERIA_NK.md](00_MAPPA_LIBRERIA_NK.md), [README.it.md](README.it.md), [README.md](README.md), [GUIDA_INSTALLAZIONE.md](GUIDA_INSTALLAZIONE.md), [install.ps1](install.ps1), [install.sh](install.sh), [requirements.txt](requirements.txt), [Antigravity.code-workspace](Antigravity.code-workspace), [root_bridge_AGENTS.md](root_bridge_AGENTS.md), [LICENSE](LICENSE) e `NK_Hub_OneClick_Package.zip`.

---

## 3. Regola d'Oro per l'Utente

1. Non modificare manualmente i file interni di `NK_Hub/.agents/` o `NK_Hub/scripts/` durante una sessione attiva.
2. Apri [`Antigravity.code-workspace`](Antigravity.code-workspace) e avvia la sessione scrivendo `"avvia nk hub"` (o `"avvia generation"`) in chat.
3. Verifica l'ecosistema eseguendo `nk_session_bootstrap.py --preflight check --check-only`, `rsi_convergence_engine.py --verify --strict-verify --diff-aware` e `platform_runner.py --pytest-isolated`.
