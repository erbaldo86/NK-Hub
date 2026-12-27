#!/usr/bin/env bash
# NK Hub 1-Click Automated Installer (Core ABI: 1.0.0-Generation)
set -eu
export PYTHONDONTWRITEBYTECODE=1
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8

if [ -n "${1:-}" ]; then
    NK_MODEL_PROFILE="$1"
fi
REQ_PROFILE="$(printf '%s' "${NK_MODEL_PROFILE:-generation}" | tr '[:upper:]' '[:lower:]')"
case "$REQ_PROFILE" in
    generation|standard) export NK_MODEL_PROFILE="$REQ_PROFILE" ;;
    carbon|carbon_gen|neon|pro|argon)
        echo "[WARN] Profilo legacy '$REQ_PROFILE' deprecato; uso profilo canonico 'generation'." >&2
        export NK_MODEL_PROFILE="generation"
        ;;
    flash)
        echo "[WARN] Profilo legacy 'flash' deprecato; uso profilo canonico 'standard'." >&2
        export NK_MODEL_PROFILE="standard"
        ;;
    *) export NK_MODEL_PROFILE="generation" ;;
esac

if [ -n "${BASH_VERSION:-}" ]; then
    set -o pipefail
    SCRIPT_PATH="${BASH_SOURCE[0]:-$0}"
else
    echo "[WARN] Esecuzione rilevata senza Bash; attivo fallback POSIX \$0." >&2
    SCRIPT_PATH="$0"
fi
SCRIPT_DIR="$(cd -P -- "$(dirname -- "$SCRIPT_PATH")" && pwd -P)"
if [ -d "$SCRIPT_DIR/../scripts" ]; then
    cd "$SCRIPT_DIR/.."
else
    cd "$SCRIPT_DIR"
fi

echo "========================================================="
echo "Inizializzazione NK Hub (Core ABI: 1.0.0-Generation)"
echo "Profilo: NK_MODEL_PROFILE=$NK_MODEL_PROFILE (supporta generation|standard; default generation)"
echo "========================================================="

mkdir -p "../.agents"
SKILLS_NORM="$(tr -d ' \n\r\t' < "../.agents/skills.json" 2>/dev/null || true)"
if [ ! -s "../.agents/skills.json" ] || [ -z "$SKILLS_NORM" ] || [ "$SKILLS_NORM" = "{}" ]; then
    printf '{\n  "entries": [\n    {\n      "path": "NK_Hub/.agents/skills"\n    }\n  ]\n}\n' > "../.agents/skills.json"
    echo "[OK] Configurato file manifesto ../.agents/skills.json."
fi
PLUGINS_NORM="$(tr -d ' \n\r\t' < "../.agents/plugins.json" 2>/dev/null || true)"
if [ ! -s "../.agents/plugins.json" ] || [ -z "$PLUGINS_NORM" ] || [ "$PLUGINS_NORM" = "{}" ]; then
    printf '{\n  "entries": [\n    {\n      "path": "NK_Hub/.agents/plugins"\n    }\n  ]\n}\n' > "../.agents/plugins.json"
    echo "[OK] Configurato file manifesto ../.agents/plugins.json."
fi
if [ -f "nk_docs_and_setup/root_bridge_AGENTS.md" ]; then
    if [ ! -f "../.agents/AGENTS.md" ] || ! cmp -s "nk_docs_and_setup/root_bridge_AGENTS.md" "../.agents/AGENTS.md"; then
        cp -f "nk_docs_and_setup/root_bridge_AGENTS.md" "../.agents/AGENTS.md"
        echo "[OK] Sincronizzato bridge radice ../.agents/AGENTS.md da root_bridge_AGENTS.md."
    else
        echo "[OK] Bridge radice ../.agents/AGENTS.md allineato."
    fi
fi
if [ -f ".agents/workflows/validate.md" ]; then
    mkdir -p "../.agents/workflows"
    if [ ! -f "../.agents/workflows/validate.md" ] || ! cmp -s ".agents/workflows/validate.md" "../.agents/workflows/validate.md"; then
        cp -f ".agents/workflows/validate.md" "../.agents/workflows/validate.md"
        echo "[OK] Sincronizzato ../.agents/workflows/validate.md."
    fi
fi
if [ -f ".agents/rules/code_shape_and_hygiene.md" ]; then
    mkdir -p "../.agents/rules"
    if [ ! -f "../.agents/rules/code_shape_and_hygiene.md" ] || ! cmp -s ".agents/rules/code_shape_and_hygiene.md" "../.agents/rules/code_shape_and_hygiene.md"; then
        cp -f ".agents/rules/code_shape_and_hygiene.md" "../.agents/rules/code_shape_and_hygiene.md"
        echo "[OK] Sincronizzato ../.agents/rules/code_shape_and_hygiene.md."
    fi
fi

if [ -d ".agents" ]; then
    echo "[OK] Cartella .agents/ rilevata (4 Sub-Agenti Nativi, 6 Skill Playbook, 23 script in scripts/, 3 lock unificati, 5 nodi [0]..[4], NK_MODEL_PROFILE=$NK_MODEL_PROFILE)."
fi

PY_CMD=""
for _cand in python python3; do
    if command -v "$_cand" >/dev/null 2>&1 && "$_cand" -S -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >/dev/null 2>&1; then
        PY_CMD="$_cand"
        break
    fi
done
if [ -z "$PY_CMD" ]; then
    echo "[WARN] Python 3.11+ non trovato nel PATH (python/python3 assenti o < 3.11); installa Python >= 3.11." >&2
    exit 1
fi

if [ -f ".agents/plugins/nk-gate/mcp_config.json" ]; then
    echo "[OK] mcp_config.json presente (MCP disabilitato in LeanCore v5.1)."
fi

REQ_FILE=""
if [ -f "nk_docs_and_setup/requirements.txt" ]; then
    REQ_FILE="nk_docs_and_setup/requirements.txt"
elif [ -f "requirements.txt" ]; then
    REQ_FILE="requirements.txt"
fi
if [ -n "$REQ_FILE" ]; then
    IN_VENV="$("$PY_CMD" -S -B -u -c "import sys; print('1' if sys.prefix != getattr(sys, 'base_prefix', sys.prefix) else '0')")"
    IS_PEP668="$("$PY_CMD" -B -u -c "import pathlib, sysconfig; std = pathlib.Path(sysconfig.get_path('stdlib')); print('1' if ((std / 'EXTERNALLY-MANAGED').is_file() or (std.parent / 'EXTERNALLY-MANAGED').is_file()) else '0')")"
    if [ "$IN_VENV" = "0" ] && [ "$IS_PEP668" = "1" ]; then
        if "$PY_CMD" -B -u -c "import pydantic, psutil, pytest, pytest_cov, pytest_asyncio, fastapi, httpx" >/dev/null 2>&1 && command -v ruff >/dev/null 2>&1; then
            echo "[OK] Ambiente PEP 668 rilevato; dipendenze core gia disponibili."
        else
            echo "[ERR] Ambiente Python gestito esternamente (PEP 668). Attiva un virtualenv prima di installare $REQ_FILE." >&2
            exit 1
        fi
    else
        echo "[INFO] Installazione dipendenze da $REQ_FILE..."
        "$PY_CMD" -B -u -m pip install --disable-pip-version-check -r "$REQ_FILE"
        echo "[OK] Dipendenze installate con successo."
    fi
fi

mkdir -p ".staging/lanes" "nk_tracking/manifests" "nk_tracking/anchor"
if [ ! -f "nk_tracking/anchor/session_anchor.jsonl" ]; then
    INIT_UTC="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    printf '{"event":"INSTALLER_INITIALIZED","timestamp":"%s","status":"INITIALIZED"}\n' "$INIT_UTC" > "nk_tracking/anchor/session_anchor.jsonl"
    echo "[OK] Inizializzato session_anchor.jsonl canonico."
fi
if [ -f "scripts/_internal/nk_common/session_grant_store.py" ] && [ -f "scripts/_internal/nk_common/command_ledger.py" ] && [ -f "scripts/_internal/nk_common/governance_seal.py" ]; then
    "$PY_CMD" -S -B -u -c "import sys; sys.path.insert(0, 'scripts'); from _internal.nk_common.governance_seal import ensure_governance_lock_hmac_key; from _internal.nk_common.session_grant_store import ensure_session_grant_hmac_key; from _internal.nk_common.command_ledger import ensure_report_signing_hmac_key; print('[HMAC-KEYS]', ensure_governance_lock_hmac_key(repo_root='.'), ensure_session_grant_hmac_key(), ensure_report_signing_hmac_key())"
fi
if [ -f "scripts/nk_transcript_tools.py" ] && [ -f "nk_tracking/governance_lock.json" ]; then
    "$PY_CMD" -B -u scripts/nk_transcript_tools.py oracle-lock verify --lock-file nk_tracking/governance_lock.json --target scripts --manifest-only
    "$PY_CMD" -B -u scripts/nk_transcript_tools.py oracle-lock seal-local --lock-file nk_tracking/governance_lock.json --target scripts
fi
if [ -f "scripts/rsi_convergence_engine.py" ]; then
    "$PY_CMD" -B -u -c "import sys; sys.path.insert(0, 'scripts'); from rsi_convergence_engine import ensure_canary_holdout_file; print('[CANARY-INIT]', ensure_canary_holdout_file())"
fi

if [ -f "scripts/nk_session_bootstrap.py" ]; then
    "$PY_CMD" -B -u scripts/nk_session_bootstrap.py
fi
if [ -f "scripts/nk_session_handoff.py" ]; then
    "$PY_CMD" -B -u scripts/nk_session_handoff.py --verify-registry
fi
if [ -f "scripts/adr_engine.py" ]; then
    "$PY_CMD" -B -u scripts/adr_engine.py --verify --check-invariants --root . --json
fi
if [ -f "scripts/_internal/nk_common/code_shape.py" ]; then
    "$PY_CMD" -B -u scripts/_internal/nk_common/code_shape.py --check
fi
if [ -f "tests/test_g0_p0_fast.py" ]; then
    echo "[INFO] Esecuzione smoke P0 pytest diretto (LeanCore v5.1)..."
    "$PY_CMD" -B -u -m pytest tests/test_g0_p0_fast.py -p no:cacheprovider -q --tb=short
elif [ -d "tests" ]; then
    echo "[INFO] Esecuzione verifica reale pytest..."
    "$PY_CMD" -B -u -m pytest tests -p no:cacheprovider -q --tb=short
fi
echo "[OK] NK Hub (LeanCore v5.1) verificato con successo."
