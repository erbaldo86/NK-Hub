---
title: "NK Genome: Skill Index O(1)"
version: "1.0.0-Generation"
release_version: "1.0.0-Generation"
rsi_profile: "ste100_rsi"
---

# Indice Skill O(1) (`SKILL_INDEX.md`)

Manifesto `1.0.0-Generation` con `5` domini (`7` shard), `6` skill e `18` script.

## 1. Domini Funzionali (`DOM-01..DOM-05`)

| ID | Nome | Skill Primaria | Skill | Script | Shard |
| --- | --- | --- | --- | --- | --- |
| DOM-01 | GOV_AND_ROUTING | NK-Orchestrator | 1 | 8 | `shards/DOM-01.json` |
| DOM-02 | IDEATION_AND_ARCH | NK-System-Architect | 1 | 0 | `shards/DOM-02.json` |
| DOM-03 | BUILD_AND_HEAL | NK-Python-Async-Builder | 1 | 3 | `shards/DOM-03.json` |
| DOM-04 | AUDIT_DAST_AND_RCA | NK-Security-Auditor | 2 | 4 | `shards/DOM-04.json` |
| DOM-05 | MEMORY_TELEMETRY_AND_DOCS | NK-Scribe-Memory | 1 | 3 | `shards/DOM-05.json` |

## 2. Skill Canoniche

| Skill | Dominio | Sub-Agente | Livello | SHA-256 |
| --- | --- | --- | --- | --- |
| NK-Oracle-Evaluator | DOM-04 | NK-RSI-Auditor | HIGH | 93478c36 |
| NK-Orchestrator | DOM-01 | Orchestrator-Direct | HIGH | 20fb041a |
| NK-Python-Async-Builder | DOM-03 | NK-Builder-Agent | HIGH | fb745eda |
| NK-Scribe-Memory | DOM-05 | NK-Scribe-Agent | HIGH | a8da1aad |
| NK-Security-Auditor | DOM-04 | NK-RSI-Auditor | HIGH | 4f18c25d |
| NK-System-Architect | DOM-02 | NK-Specifier-Agent | HIGH | 84a2aef0 |

## 3. Script, Igiene e Lookup

Igiene globale: `35` skill esterne attive su `41` totali.
Dettagli CLI e SHA script risiedono in `shards/DOM-00.json`..`DOM-06.json`.
Usa `nk_session_handoff.py --verify-registry` per controllo O(1).
