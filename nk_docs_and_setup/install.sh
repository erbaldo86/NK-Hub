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

if [ -d ".agents" ]; then
    echo "[OK] Cartella .agents/ rilevata (4 Sub-Agenti Nativi, 6 Skill Playbook, 16 script in scripts/, 3 lock unificati, 5 nodi [0]..[4], NK_MODEL_PROFILE=$NK_MODEL_PROFILE)."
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
    "$PY_CMD" -S -B -u -c "import json, os, pathlib, sys; d = json.loads(pathlib.Path('.agents/plugins/nk-gate/mcp_config.json').read_text(encoding='utf-8')); srv = d['mcpServers']['nk-sovereign-mcp']; args = srv['args']; py_name = os.path.basename(sys.argv[1]).lower(); assert srv['command'] in ('python', 'python3', py_name) and all(f in args for f in ('-I', '-S', '-B', '-u')) and any('nk_sovereign_mcp.py' in str(a) for a in args); print('[OK] mcp_config.json valido:', srv['command'], ' '.join(args))" "$PY_CMD"
else
    echo "[WARN] File .agents/plugins/nk-gate/mcp_config.json non trovato."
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
        if "$PY_CMD" -B -u -c "import pydantic, psutil, pytest, pytest_cov, pytest_asyncio, fastapi, httpx" >/dev/null 2>&1; then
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
if [ -f "scripts/nk_sovereign_mcp.py" ]; then
    "$PY_CMD" -I -S -B -u scripts/nk_sovereign_mcp.py --repo-root . --diagnose-lock
    MCP_SMOKE_OUT="$(printf '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05"}}\n{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}\n' | "$PY_CMD" -I -S -B -u scripts/nk_sovereign_mcp.py --repo-root .)"
    printf '%s\n' "$MCP_SMOKE_OUT" | "$PY_CMD" -S -B -u -c "import json, sys; lines = [json.loads(l) for l in sys.stdin if l.strip()]; assert len(lines) == 2 and lines[0]['result']['serverInfo']['name'] == 'nk-sovereign-mcp' and len(lines[1]['result']['tools']) == 9, f'Unexpected MCP output: {lines}'; print('[OK] nk-sovereign-mcp JSON-RPC smoke:', len(lines[1]['result']['tools']), 'tool')"
fi
if [ -f "scripts/rsi_convergence_engine.py" ] && [ -d "tests" ]; then
    echo "[INFO] Esecuzione verifica reale RSI (SSOT: nk_tracking/quality_baseline.json)..."
    "$PY_CMD" -B -u scripts/rsi_convergence_engine.py --verify --strict-verify --diff-aware
elif [ -f "scripts/platform_runner.py" ] && [ -d "tests" ]; then
    echo "[INFO] Esecuzione verifica pytest isolata su NVMe..."
    "$PY_CMD" -B -u scripts/platform_runner.py --pytest-isolated
elif [ -d "tests" ]; then
    echo "[INFO] Esecuzione verifica reale pytest (SSOT: nk_tracking/quality_baseline.json)..."
    "$PY_CMD" -B -u -m pytest tests -p no:cacheprovider -q
fi
echo "[OK] NK Hub (Core ABI: 1.0.0-Generation) verificato con successo. Scrivi in chat: 'avvia nk hub' o 'avvia generation'"
