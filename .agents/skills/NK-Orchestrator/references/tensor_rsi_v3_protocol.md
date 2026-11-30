# Protocollo Operativo Tensor-RSI v3 (`v1.0.0-Generation`)

> **Ambito:** Control Plane `DOM-01` (`NK_Hub/scripts/tensor_rsi.py`), Policy ACS, `epsilon`-Pareto Gate e `2PC` (`[RULE-STE100]`).

## 1. Control Plane `DOM-01` e Ticket HMAC
1. Esegui ogni transizione via `NK_Hub/scripts/tensor_rsi.py` (`--step`, `--ticket`, `--input`, `--root`, `--lane-id`, `--json`).
2. Firma i ticket `trsi1.<payload>.<hmac>` con chiave HMAC esterna e anti-replay `step_seq` sotto `Win32NamedMutex`.
3. Classifica l'intento su `4` track: `IMPROVEMENT`, `OPTIMIZATION`, `CONTROL`, `DOC_SPEC`.

## 2. Policy ACS e `epsilon`-Pareto Gate
1. Leggi `fastguard_<cid>.json` (`Z0..Z3`): riduci branching (`3 -> 1` su `Z1/Z2`) e blocca mutazioni su `Z3`.
2. Valuta `Tier 0` (`G_hard_code`/`G_hard_doc`), `Tier 1` (`epsilon = 0`) e `Tier 2` (`epsilon`-Pareto); emetti `CONVERGED_OPTIMAL` solo con `g_hard == 1` e `q_v2 == 100.0`.
3. Rimuovi `last_summary` e narrative persuasive L3 via `strip_l3_persuasive_narrative(bundle)` prima dell'audit `DOM-04`.

## 3. Bandit e Blocco `2PC`
1. Gestisci `ParetoArchive <= 12`, `NoveltyGate`, `CladeBandit` (`K=4`) e stop `VoI` (`g_hard == 1`, `k >= 2`).
2. Il fast-path `TIER_A` promuove senza `ACTIVE.json`; per `TIER_B`, `win32_2pc_engine.py` esige `ACTIVE.json` (`accepted == True`, hash corrente) e `nonce_store.py`.
3. L'oracolo esige `true_branch >= 82.0%`, `tensor_rsi_lock.json` integro e tracciamento holdout in `transcript_scan.py`.
