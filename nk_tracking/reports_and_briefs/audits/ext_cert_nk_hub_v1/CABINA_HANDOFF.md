# CABINA_HANDOFF — Finding in Lease `cabina_remed_r1` (`STRICT NO-TOUCH`)

> **Generato:** `2026-12-20T02:50:13.404271+00:00`
> **Motivo:** La lane attiva `cabina_remed_r1` detiene lease sui file seguenti. Nessuna sub-lane di `ext_cert_nk_hub_v1` tocca questi file né `.staging/lanes/cabina_remed_r1/`.
> **Finding assegnati:** `8` (`P0=1`, `P1=3`, `P2=2` + `F-010` coordinamento).

## 1. Inventario Completo `NO-TOUCH` (`28` file in `.staging/lanes/cabina_remed_r1/`)
* **`nk_genome/PATCH_NOTES.md`** *(in `declared_write_set`)*
* **`nk_genome/SKILL_INDEX.md`** *(staged metadata)*
* **`nk_genome/nk_registry_manifest.json`** *(staged metadata)*
* **`nk_genome/shards/DOM-00.json`** *(staged metadata)*
* **`nk_genome/shards/DOM-01.json`** *(staged metadata)*
* **`nk_genome/shards/DOM-02.json`** *(staged metadata)*
* **`nk_genome/shards/DOM-03.json`** *(staged metadata)*
* **`nk_genome/shards/DOM-04.json`** *(staged metadata)*
* **`nk_genome/shards/DOM-05.json`** *(staged metadata)*
* **`nk_genome/shards/DOM-06.json`** *(staged metadata)*
* **`nk_tracking/internal_integrity_index.json`** *(staged metadata)*
* **`scripts/_internal/nk_hook_gate/__init__.py`** *(in `declared_write_set`)*
* **`scripts/_internal/nk_hook_gate/ast_inline_guard.py`** *(in `declared_write_set`)*
* **`scripts/_internal/nk_hook_gate/cabina_l0_nudge.py`** *(in `declared_write_set`)*
* **`scripts/_internal/nk_hook_gate/cli_dispatch.py`** *(in `declared_write_set`)*
* **`scripts/_internal/nk_hook_gate/constants.py`** *(in `declared_write_set`)*
* **`scripts/_internal/nk_hook_gate/orchestration_gate.py`** *(in `declared_write_set`)*
* **`scripts/_internal/nk_hook_gate/path_safety.py`** *(in `declared_write_set`)*
* **`scripts/_internal/nk_hook_gate/pre_invocation.py`** *(in `declared_write_set`)*
* **`scripts/_internal/nk_hook_gate/pre_invocation_state.py`** *(in `declared_write_set`)*
* **`scripts/_internal/nk_hook_gate/shell_parser.py`** *(in `declared_write_set`)*
* **`scripts/_internal/nk_hook_gate/shell_tokenize.py`** *(in `declared_write_set`)*
* **`scripts/_internal/nk_hook_gate/stop_evidence.py`** *(in `declared_write_set`)*
* **`scripts/_internal/nk_hook_gate/target_classifier.py`** *(in `declared_write_set`)*
* **`scripts/_internal/nk_hook_gate/turbo_policy_guard.py`** *(in `declared_write_set`)*
* **`scripts/_internal/nk_hook_gate/write_gate.py`** *(in `declared_write_set`)*
* **`scripts/nk_hook_gate.py`** *(in `declared_write_set`)*
* **`tests/test_cabina_v3_boundary_and_gc_fast.py`** *(in `declared_write_set`)*

## 2. Specifiche Patch Chirurgiche per il Owner di `cabina_remed_r1`

### 1. **`B-04` (`P0`, `CONFIRMED_EXEC`)** — Scritture arbitrarie in `NK_Cabina/` da finestra `NK_Hub`
* **File:** `scripts/_internal/nk_hook_gate/path_safety.py:293-294,428-436` (`_is_safe_root_or_cabina_rel`, `_is_hub_sibling_cabina_target`)
* **Difetto:** dalla finestra `NK_Hub`, i target sotto `NK_Cabina/` escludono solo `_LOCK_NAMES_LOW`, consentendo `evil.py`, `.ps1`, `.exe` e `.cabina_control_plane`. Inoltre, quando `eff_hub.name.lower() != 'nk_hub'`, `cab_dir` risolve erroneamente dentro `eff_hub`.
* **Patch raccomandata:**
  1. Verificare sempre `eff_hub.name.lower() == "nk_hub"` prima di risolvere `cab_dir = eff_hub.parent / "NK_Cabina"`.
  2. Applicare la stessa allowlist `_is_cabina_data_subpath` (solo `state/`, `lab/`, `triage/`, zero estensioni eseguibili, zero `.cabina_control_plane` e file di controllo root) sia in `_is_hub_sibling_cabina_target` sia in `_is_safe_root_or_cabina_rel`.
* **Test di regressione:** verificare che `_is_whitelisted_outside_staging(hub.parent / "NK_Cabina" / "evil.py", hub)` e `_is_rel_parts_whitelisted(("nk_cabina", ".cabina_control_plane"))` restituiscano `False`.

### 2. **`B-40` (`P1`, `CONFIRMED_EXEC`)** — Erasure di `$(...)`/backticks in `_sanitize_staged_tokens_in_cmd`
* **File:** `scripts/_internal/nk_hook_gate/path_safety.py:381-408`
* **Difetto:** `_repl` e `_repl_temp` sostituiscono interi argomenti quotati con `__staged_safe__`/`__temp_safe__` anche se contengono `$(...)`, backtick o `NK Proget/Online`.
* **Patch raccomandata:** rifiutare la sostituzione se il token contiene `$(`, `` ` ``, `;`, `|`, `&`, `
`, o `cmd_mentions_nk_proget_online(tok)`. Ancorare `appdata/local/temp` a prefisso percorso canonico.
* **Test di regressione:** `echo "%temp%/$(whoami)"` deve mantenere `$(whoami)` inalterato per i controlli downstream.

### 3. **`B-41` (`P1`, `CONFIRMED_EXEC`)** — Bypass reparse e `nk_diagnostics` arbitrario in `_is_safe_redirection_target`
* **File:** `scripts/_internal/nk_hook_gate/path_safety.py:152,285,363,377`
* **Difetto:** `_is_safe_temp_marker_path` scatta **prima** di `_has_ancestor_reparse_escape`, e qualunque percorso fuori workspace con segmento `nk_diagnostics` (es. `C:/Windows/nk_diagnostics/out.txt`) viene accettato.
* **Patch raccomandata:** spostare `_has_ancestor_reparse_escape` **prima** di `_is_safe_temp_marker_path` e limitare `nk_diagnostics` al solo `(temp_root / "nk_diagnostics")`.
* **Test di regressione:** `_is_safe_redirection_target("C:/Windows/nk_diagnostics/out.txt", hub_root)` deve restituire `False`.

### 4. **`B-42` (`P2`, `CONFIRMED_EXEC`)** — Stripping incondizionato `\\?\` e catch fail-open in `_canonical_path`
* **File:** `scripts/_internal/nk_hook_gate/path_safety.py:85-96`
* **Difetto:** `\\?\GLOBALROOT\Device\...` viene troncato a path relativo `GLOBALROOT\...`, e gli errori `os.path.realpath` ricadono in `resolve(strict=False)`.
* **Patch raccomandata:** rifiutare namespace `GLOBALROOT`/`\\.\` prima dello stripping; limitare stripping a `\\?\<drive>:\` e `\\?\UNC\`; non mascherare `OSError` critici su path protetti.

### 5. **`B-43` (`P1`, `CONFIRMED_EXEC`)** — Handler fail-open in `pre_invocation.py`
* **File:** `scripts/_internal/nk_hook_gate/pre_invocation.py:254,304,400-404,501-520`
* **Difetto:** eccezioni inattese stampano `{}` ed escono `0` saltando gate L0; alcuni `json.loads` omettono `object_pairs_hook=no_dup_pairs_hook`.
* **Patch raccomandata:** adottare `no_dup_pairs_hook` su tutti i parser JSON di stato/stdin ed emettere risposta fail-closed / diagnostic codificata sulle eccezioni di lettura prompt/stato.

### 6. **`B-44` (`P2`, `VERIFIED_STATIC`/`CONFIRMED_EXEC`)** — Mancata idratazione `validator_cleanroom_nudge_epoch`
* **File:** `scripts/_internal/nk_hook_gate/pre_invocation.py:26-30,214-218,343,394`
* **Difetto:** `_EXTRA_L0_STR_KEYS` e `_default_state` includono `cabina_l0_nudge_epoch` ma omettono `validator_cleanroom_nudge_epoch` scritto da `validator_cleanroom_guard.py:99`; `_is_cabina_roots` controlla `any(roots)` mentre `_invoke_l0_gate` passa `roots[0]`.
* **Patch raccomandata:** aggiungere `'validator_cleanroom_nudge_epoch'` a `_EXTRA_L0_STR_KEYS` e `_default_state`, e allineare `eff_root` tra `_is_cabina_roots` e `_invoke_l0_gate`.

### 7. **`C-28` (metà doc) & `F-010` — Riconciliazione Registry & Metadati
* Dopo promozione (o scadenza/abbandono) di `cabina_remed_r1`, eseguire:
  `python -B -u scripts/nk_session_handoff.py --sync-registry`
  e allineare `nk_genome/SKILL_INDEX.md:10` ai conteggi reali di `registry_taxonomy.py` (`DOM-01=10`, `DOM-03=2`, `totale=23`), più `DOM-06.json` con `CHARTER.md`, `memories.md`, `manifest.json`.
