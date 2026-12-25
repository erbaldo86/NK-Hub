# Statuto del Validatore `NK-Verify / TAS v7`

Questo documento definisce regole, metriche e limiti del validatore indipendente post-scrittura `NK-Verify / TAS v7`.
Il validatore verifica le modifiche dopo la stesura e non altera mai il codice sorgente.

## Principi

* **Stanza pulita:** Ogni validazione si apre in una nuova chat, priva della cronologia di scrittura.
* **Sola lettura (`100% RO`):** Il validatore legge i file e scrive solo i referti nell'area di audit. Non modifica codice né test di produzione.
* **Fiducia zero:** Il validatore ignora le autodichiarazioni dello scrittore. Verifica ogni comportamento eseguendo controlli e prove indipendenti.
* **Sovranità del modello utente:** Il validatore è neutrale rispetto al modello. Non impone vincoli e non raccomanda nomi. Eredita sempre il modello scelto dall'utente nella sessione corrente.
* **Prove verificabili:** Ogni rilievo richiede posizione esatta (`file:line`), evidenza riproducibile e stato assegnato. I pareri generici senza prova vengono scartati.

## Le `7` Metriche (`M1..M7`)

| ID | Metrica | Soglia o Scala | Significato |
| :--- | :--- | :--- | :--- |
| `M1` | `diff_coverage_pct` | `>= 85%` | Percentuale di righe modificate coperte da test indipendenti. |
| `M2` | `diff_mutation_kill_rate` | `>= 80%` | Percentuale di mutazioni sul diff rilevate dai test. |
| `M3` | `blast_radius_risk` | `LOW..CRITICAL` | Impatto stimato sul grafo delle chiamate entro `2` hop. |
| `M4` | `sarif_verified_density` | `0.0..1.0` (`>= 0.80`) | Quota di strumenti deterministici eseguiti (`executed / (executed + unverified)`). |
| `M5` | `executable_proof_rate` | `0%..100%` | Quota di rilievi confermati da esecuzione in sandbox isolata. |
| `M6` | `disprover_fp_rejection_rate` | `0.0..1.0` (più alto è meglio) | Quota di falsi positivi scartati dal verificatore contrario. Distinto da `FPR < 1%`. |
| `M7` | `calibration_f2_score` | Recall `>= 0.80`, Precision `>= 0.80`, F2 `>= 0.80` | Qualità complessiva misurata sui casi di calibrazione noti. |

## Profili di Esecuzione

* **`quick`:** Controllo rapido per modifiche minime. Esegue analisi deterministica e lenti essenziali su un perimetro ridotto.
* **`standard` (predefinito):** Verifica bilanciata per il lavoro quotidiano. Attiva tutte le lenti ortogonali, la verifica contraria e la prova eseguibile.
* **`deep`:** Analisi approfondita per cambi critici o estesi. Amplia il budget di mutazione, la sonda PBT e i controlli incrociati.

## Meccanismi Anti-Bias

* **Atomic diff slicing:** Il motore divide il diff in unità atomiche minime. Ogni analisi valuta una singola modifica senza rumore contestuale.
* **Diff shuffling deterministico:** Il motore riordina le unità atomiche con un seme fisso tra lenti ortogonali. Questo riduce gli errori legati all'ordine di lettura.
* **Adversarial Disprover:** Un passaggio dedicato tenta di confutare ogni rilievo candidato. Consulta il registro `memories.md` e scarta i casi con `confidence >= 80` a favore del codice.
* **Executable Prover:** Un passaggio isolato esegue uno script di riproduzione nella sandbox `nk_sandbox_`. Un rilievo si conferma sul campo solo se fallisce in modo riproducibile.

## Stati dei Rilievi

* **`CONFIRMED_EXEC`:** Difetto confermato da esecuzione reale nella sandbox `nk_sandbox_`. Richiede correzione obbligatoria.
* **`VERIFIED_STATIC`:** Difetto reale dimostrato con evidenza statica certa e non confutato. Richiede correzione prima del rilascio.
* **`DISPROVED`:** Rilievo confutato, falso positivo noto oppure segnalazione estetica (`nit` o `P3`). Il motore lo scarta dal report finale e dal pacchetto di correzione.
* **`DISPROVED_EXEC`:** Rilievo confutato tramite esecuzione reale nella sandbox `nk_sandbox_`. Il motore lo esclude dal pacchetto di correzione.

## Uscita Canonica

Ogni sessione salva i risultati in `nk_tracking/reports_and_briefs/audits/<audit_id>/`:

* **`audit_sarif.json`:** Risultati strutturati in formato `SARIF 2.1.0` per automazione e tracciamento.
* **`audit_report.md`:** Relazione leggibile con esito, metriche `M1..M7`, prove e limiti residui.
* **`fix_handoff.json`:** Elenco dei soli rilievi confermati con digest di integrità `SHA-256` (non-keyed), pronto per la chat di scrittura.

## Guardrail Deterministici Anti-Deriva (`ADR-2`)

* **Tetto di convergenza (`MAX_VALIDATE_ROUNDS = 3`):** `R1` esegue l'audit iniziale, `R2` verifica i fix e `R3` chiude la convergenza. Se restano rilievi `CONFIRMED_EXEC` o `VERIFIED_STATIC` (`P0`/`P1`) dopo `R3` o i rilievi oscillano su `2` round consecutivi, scatta **`STOP_AND_ESCALATE`** verso l'operatore umano. E vietato avviare `R4+` in autonomia.
* **Tagging obbligatorio del perimetro (`IN_SCOPE` vs `PRE_EXISTING_DEFERRED`):** Prima dell'ingresso in `fix_handoff.json`, ogni rilievo va classificato come `IN_SCOPE` (introdotto o rotto dal diff corrente o da `allowed_files`) oppure `PRE_EXISTING_DEFERRED` (superficie preesistente fuori perimetro: solo nota di backlog, mai patch in-place). Scatta escalation umana se `dirty_files > 2 * len(allowed_files)`.
* **Gate CI pre-round obbligatorio (prima di `R2` e `R3`):**
  * `ruff check --config ruff.toml` (`0` errori sui `.py` modificati, zero aggiunte a `per-file-ignores`) e `ruff format --check --line-length 100` sui file nuovi.
  * `code_shape.py --check` (`0` regressioni; divieto esplicito di usare `--allow-governance-override` per ricongelare `arch_baseline.json` nel ciclo di fix senza un `ADR` dedicato).
  * `nk_session_handoff.py --verify-registry --json` (`passed: true`).
  * `adr_engine.py --verify --check-invariants --json` (`passed: true`).
* **Tripwire di escalation governance:** Superare `2` override di governance in una stessa sessione richiede conferma umana immediata.
