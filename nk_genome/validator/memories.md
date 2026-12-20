# Registro dei Falsi Positivi (`memories.md`)

Questo file raccoglie i pattern verificati che il validatore esclude dai rilievi reali.
L'Adversarial Disprover consulta questo registro prima di confermare qualsiasi segnalazione.

Ogni nuova voce richiede ancora esatta (`regex` o campo), evidenza tecnica e data di revisione o scadenza.
Rimuovi una voce scaduta oppure quando il pattern o il file di riferimento cambia.

| ID | Pattern | File/Scope | Motivo Esclusione | Data | Revisione / Scadenza |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `FP-001` | `^[0-9a-f]{64}$` (impronta `SHA-256` in campi `files`/`combined_sha256`/`event_sha256`). | `nk_tracking/oracle_lock.json`, `nk_tracking/governance_lock.json`, `nk_tracking/internal_integrity_index.json` | Sono impronte di integrità pubbliche e non contengono chiavi, token o credenziali riservate. | `2026-12-19` | `2027-06-19` |
| `FP-002` | `^ep_[0-9]+_[0-9a-f]{6,}$` (chiave episodica locale nei file di stato memoria). | `nk_tracking/memory_3tier/` | Sono identificatori tecnici generati per indicizzare le memorie locali. Non danno accesso a servizi esterni. | `2026-12-19` | `2027-06-19` |
| `FP-003` | `subprocess\.run\(\[[^\]]+\],.*shell=False` con eseguibile canonico verificato e lista argomenti fidati. | `scripts/*.py` | Nessuna shell attiva. Non esclude mai argv non fidati, `argument injection`, interpreti (`-c`) o binari non verificati. | `2026-12-19` | `2027-03-19` |
