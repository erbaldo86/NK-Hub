"""Compilatore monotonico L0-REFINE -> ADR/Brief con 4 invarianti legali adr_engine, Dual-Target e sigillo HMAC."""

from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from _internal.nk_common.io import atomic_write_json, canonical_json_bytes, is_reparse_entry, is_valid_sha256_hex, no_dup_pairs_hook
from _internal.nk_common.paths import get_hooks_temp_dir_common
from _internal.nk_common.project_layout import _VALID_TEMPLATES
from _internal.nk_common.session_grant_store import sign_l0_gate_payload, verify_l0_gate_hmac

__all__ = [
    "check_intake_monotonicity", "compile_intake_spec", "compile_and_seal_intake_for_l0",
    "resolve_intake_template", "write_intake_seal", "verify_intake_seal",
]

_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_LEGAL_INV_TYPES = frozenset(("require_file", "forbid_import", "forbid_path", "max_loc"))
_PROTECTED_ISOLATIONS = frozenset(("multi_user_rbac", "multi_tenant"))
_TEMPLATE_SECURITY_FILES: Dict[str, Tuple[str, ...]] = {
    "python": ("src/auth/access_guard.py", "tests/test_idor_isolation.py"),
    "fullstack": ("backend/src/auth/access_guard.py", "backend/tests/test_idor_isolation.py"),
    "node-ts": ("src/auth/accessGuard.ts", "tests/idor_isolation.test.ts"),
}
_TEMPLATE_PY_TEST_GLOBS: Dict[str, str] = {"python": "tests/**/*.py", "fullstack": "backend/tests/**/*.py"}
_TEMPLATE_SRC_GLOBS: Dict[str, str] = {"python": "src/**/*.py", "fullstack": "backend/src/**/*.py"}


def _clean_token(raw: str, label: str) -> str:
    val = str(raw or "").strip()
    if not _SAFE_TOKEN_RE.fullmatch(val):
        raise ValueError(f"{label}_invalid:{raw!r}")
    return val


def _build_requirements(mission_kind: str, data_isolation: str, answers: Mapping[str, Any]) -> List[Dict[str, Any]]:
    reqs: List[Dict[str, Any]] = [{"id": f"R-MISSION-{mission_kind}", "mandatory": True, "source": "intake"}]
    if data_isolation in _PROTECTED_ISOLATIONS:
        reqs.append({"id": "R-SEC-IDOR", "mandatory": True, "isolation": data_isolation, "source": "default_security"})
    for key in sorted(answers):
        if key != "extra_scopes" and str(answers[key] or "").strip():
            reqs.append({"id": f"R-SLOT-{key.upper()}", "mandatory": False, "value": str(answers[key]).strip()})
    return reqs


def _build_adr_invariants(template: str, data_isolation: str) -> List[Dict[str, Any]]:
    invs: List[Dict[str, Any]] = [
        {"type": "forbid_path", "pattern": "**/.env"},
        {"type": "forbid_path", "pattern": "**/*.pem"},
        {"type": "forbid_path", "pattern": "**/*.key"},
    ]
    if py_test_glob := _TEMPLATE_PY_TEST_GLOBS.get(template):
        invs.append({"type": "forbid_import", "module": "unittest.mock", "scope_glob": py_test_glob})
    if src_glob := _TEMPLATE_SRC_GLOBS.get(template):
        invs.append({"type": "max_loc", "scope_glob": src_glob, "limit": 600})
    if data_isolation in _PROTECTED_ISOLATIONS:
        for req_path in _TEMPLATE_SECURITY_FILES.get(template, ()):
            invs.append({"type": "require_file", "path": req_path})
    return [i for i in invs if i["type"] in _LEGAL_INV_TYPES]


def _extract_mandatory_ids(spec: Optional[Mapping[str, Any]]) -> List[str]:
    if not isinstance(spec, Mapping):
        return []
    raw_reqs = spec.get("requirements") or ()
    return sorted({str(r["id"]) for r in raw_reqs if isinstance(r, Mapping) and r.get("mandatory") is True and r.get("id")})


def check_intake_monotonicity(
    prev_spec: Optional[Mapping[str, Any]], next_spec: Mapping[str, Any], *, supersede_approved: bool = False,
) -> Dict[str, Any]:
    """Impedisce rimozione silenziosa di requisiti mandatory=True imponendo ADR_AMENDMENT_REQUIRED / REFINE-A."""
    prev_mand, next_mand = set(_extract_mandatory_ids(prev_spec)), set(_extract_mandatory_ids(next_spec))
    dropped = sorted(prev_mand - next_mand)
    if not dropped:
        return {"allowed": True, "status": "OK", "refine_action": None, "dropped_mandatory": [], "supersede_required": False}
    if supersede_approved:
        return {"allowed": True, "status": "SUPERSEDE_APPROVED", "refine_action": "REFINE-A", "dropped_mandatory": dropped, "supersede_required": True}
    return {"allowed": False, "status": "ADR_AMENDMENT_REQUIRED", "refine_action": "REFINE-A", "dropped_mandatory": dropped, "supersede_required": True}


def _render_lite_brief_markdown(brief_id: str, intake_spec: Mapping[str, Any]) -> str:
    spec_json = json.dumps(intake_spec, indent=2, ensure_ascii=False)
    return f"# Intake Brief: {brief_id}\n\n- **Target Tier:** `TIER_A` (`ADR_LITE`)\n- **Isolation:** `{intake_spec['data_isolation']}`\n\n```json\n{spec_json}\n```\n"


_PY_STACK_HINTS: Tuple[str, ...] = ("python", "fastapi", "django", "flask")
_FE_STACK_HINTS: Tuple[str, ...] = ("next", "react", "vite", "frontend")
_ANSWER_STACK_HINTS: Tuple[str, ...] = ("fullstack", "node", "typescript", *_PY_STACK_HINTS, *_FE_STACK_HINTS)


def _has_any_token(src: str, tokens: Tuple[str, ...]) -> bool:
    return any(tok in src for tok in tokens)


def _is_fullstack_hint(src: str, stk: str) -> bool:
    return "fullstack" in src or "next" in stk or (_has_any_token(src, _PY_STACK_HINTS) and _has_any_token(src, _FE_STACK_HINTS))


def _is_node_ts_hint(src: str) -> bool:
    return "node" in src or "typescript" in src or _has_any_token(src, _FE_STACK_HINTS)


def _template_from_answers(answers: Optional[Mapping[str, Any]], prompt_text: str = "") -> str:
    stk = str((answers or {}).get("target_stack") or "").lower()
    src = stk if _has_any_token(stk, _ANSWER_STACK_HINTS) else (prompt_text or "").lower()
    if _is_fullstack_hint(src, stk):
        return "fullstack"
    return "node-ts" if _is_node_ts_hint(src) else "python"


def resolve_intake_template(ws_root: Optional[Path], answers: Optional[Mapping[str, Any]] = None, prompt_text: str = "") -> str:
    """Risolve il template applicativo reale da nk_project.json, layout workspace, risposte intake o prompt."""
    if ws_root is not None and Path(ws_root).is_dir():
        ws = Path(ws_root)
        cfg_p = ws / "nk_project.json"
        if cfg_p.is_file() and not is_reparse_entry(cfg_p):
            try:
                cfg = json.loads(cfg_p.read_text(encoding="utf-8-sig"))
                tpl = str(cfg.get("template") or "").strip() if isinstance(cfg, dict) else ""
                if tpl in _VALID_TEMPLATES:
                    return tpl
            except (OSError, ValueError):
                pass
        from _internal.nk_common.project_layout import resolve_project_layout

        lay = resolve_project_layout(ws)
        if (lay_tpl := str(lay.get("template") or "").strip()) in _VALID_TEMPLATES:
            return lay_tpl
        if lay.get("has_python_backend") and lay.get("has_frontend"):
            return "fullstack"
        if lay.get("has_frontend") and not lay.get("has_python_backend"):
            return "node-ts"
    return _template_from_answers(answers, prompt_text=prompt_text)


def compile_intake_spec(
    *, brief_id: str, mission_kind: str, data_isolation: str = "multi_user_rbac",
    template: str = "python", answers: Optional[Mapping[str, Any]] = None,
    adr_mode: str = "ADR_NONE", prev_spec: Optional[Mapping[str, Any]] = None,
    supersede_approved: bool = False,
) -> Dict[str, Any]:
    """Compila risposte L0-REFINE in TIER_C (M1/ADR_COUNCIL/Supersede) o TIER_A (M2 ordinaria)."""
    clean_bid = _clean_token(brief_id, "brief_id")
    clean_tpl = template if template in _VALID_TEMPLATES else "python"
    clean_iso = str(data_isolation or "multi_user_rbac").strip() or "multi_user_rbac"
    clean_ans = {str(k): v for k, v in (answers or {}).items() if str(k) != "extra_scopes"}
    reqs = _build_requirements(mission_kind, clean_iso, clean_ans)
    mand_ids = [str(r["id"]) for r in reqs if r.get("mandatory")]
    intake_spec: Dict[str, Any] = {
        "schema_version": "v1", "brief_id": clean_bid, "mission_kind": mission_kind,
        "template": clean_tpl, "data_isolation": clean_iso, "requirements": reqs,
        "mandatory_ids": mand_ids, "answers": clean_ans,
    }
    mono = check_intake_monotonicity(prev_spec, intake_spec, supersede_approved=supersede_approved)
    if not mono["allowed"]:
        return {
            "status": "ADR_AMENDMENT_REQUIRED", "refine_action": "REFINE-A", "target_tier": "TIER_C",
            "effective_adr_mode": "ADR_COUNCIL", "waves": 1, "monotonicity": mono,
            "intake_spec": intake_spec, "adr_invariants": [], "target_files": [],
        }
    is_council = (mission_kind == "M1_NEW_APP") or (adr_mode == "ADR_COUNCIL") or bool(mono["supersede_required"])
    if is_council:
        return {
            "status": "COMPILED", "refine_action": mono["refine_action"], "target_tier": "TIER_C",
            "effective_adr_mode": "ADR_COUNCIL", "waves": 1, "monotonicity": mono,
            "intake_spec": intake_spec, "adr_invariants": _build_adr_invariants(clean_tpl, clean_iso),
            "nk_project_v2": {"schema_version": 2, "template": clean_tpl, "ux_mode": "vibe", "data_isolation": clean_iso, "intake_spec": intake_spec},
            "target_files": ["DECISIONS.md", "nk_project.json"],
        }
    report_rel = f"nk_tracking/reports_and_briefs/intake_{clean_bid}.md"
    return {
        "status": "COMPILED", "refine_action": None, "target_tier": "TIER_A",
        "effective_adr_mode": "ADR_LITE", "waves": 1, "monotonicity": mono,
        "intake_spec": intake_spec, "adr_invariants": [],
        "brief_report_path": report_rel, "brief_report_markdown": _render_lite_brief_markdown(clean_bid, intake_spec),
        "target_files": [report_rel],
    }


def write_intake_seal(
    repo_root: Path, conv_id: str, brief_id: str, compiled: Mapping[str, Any],
    *, hooks_dir: Optional[Path] = None, key_path: Optional[Path] = None,
) -> Path:
    """Scrive e firma HMAC off-repo intake_seal_<cid>_<brief_id>.json in %TEMP%/nk_hooks/."""
    clean_cid, clean_bid = _clean_token(conv_id, "conv_id"), _clean_token(brief_id, "brief_id")
    eff_hooks = Path(hooks_dir) if hooks_dir is not None else get_hooks_temp_dir_common(create=True)
    seal_path = eff_hooks / f"intake_seal_{clean_cid}_{clean_bid}.json"
    spec_obj = compiled.get("intake_spec") if isinstance(compiled.get("intake_spec"), Mapping) else compiled
    spec_sha = hashlib.sha256(canonical_json_bytes(spec_obj)).hexdigest()
    payload = {
        "seal_kind": "intake_seal_v1", "brief_id": clean_bid,
        "mission_kind": str(spec_obj.get("mission_kind") or "UNKNOWN"),
        "target_tier": str(compiled.get("target_tier") or "TIER_A"),
        "mandatory_ids": list(spec_obj.get("mandatory_ids") or ()),
        "spec_sha256": spec_sha, "ts": time.time(),
    }
    signed = sign_l0_gate_payload(payload, repo_root=repo_root, conv_id=clean_cid, key_path=key_path)
    ok, err = atomic_write_json(seal_path, signed, sort_keys=True, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
    if not ok:
        raise OSError(f"Scrittura intake_seal fallita: {err}")
    return seal_path


def verify_intake_seal(
    seal_path: Path, repo_root: Path, conv_id: str,
    *, expected_brief_id: Optional[str] = None, key_path: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Verifica HMAC, conv_id, repo_hash12 e checksum spec di intake_seal_*.json."""
    if is_reparse_entry(seal_path) or not seal_path.is_file():
        return None
    try:
        clean_cid = _clean_token(conv_id, "conv_id")
        data = json.loads(seal_path.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("seal_kind") != "intake_seal_v1" or not is_valid_sha256_hex(data.get("spec_sha256")):
        return None
    if expected_brief_id and str(data.get("brief_id") or "") != expected_brief_id:
        return None
    return data if verify_l0_gate_hmac(data, conv_id=clean_cid, repo_root=repo_root, key_path=key_path) else None


def _load_prev_spec_from_project(ws_root: Path) -> Optional[Dict[str, Any]]:
    cfg_p = ws_root / "nk_project.json"
    if not cfg_p.is_file() or is_reparse_entry(cfg_p):
        return None
    try:
        raw = json.loads(cfg_p.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    spec = raw.get("intake_spec") if isinstance(raw, dict) else None
    return dict(spec) if isinstance(spec, dict) else None


def compile_and_seal_intake_for_l0(
    ws_root: Path, conv_id: str, brief_id: str, intake_obj: Mapping[str, Any],
    *, hooks_dir: Path, adr_mode: str = "ADR_NONE", prompt_text: str = "",
    prev_spec: Optional[Mapping[str, Any]] = None, supersede_approved: bool = False,
) -> Optional[Dict[str, Any]]:
    """Compila e sigilla HMAC lo spec L0-READY verificando monotonicita rispetto a nk_project.json."""
    from _internal.vibe_sprint_router.vibe_presenter import is_vibe_flag_enabled

    ws_p = Path(ws_root)
    if not is_vibe_flag_enabled("compiler_enabled", ws_p):
        return None
    ans_d = intake_obj.get("answers") if isinstance(intake_obj.get("answers"), Mapping) else {}
    eff_prev = prev_spec if prev_spec is not None else _load_prev_spec_from_project(ws_p)
    compiled = compile_intake_spec(
        brief_id=brief_id, mission_kind=str(intake_obj.get("mission_kind") or "UNKNOWN"),
        data_isolation=str(intake_obj.get("data_isolation") or "multi_user_rbac"),
        template=resolve_intake_template(ws_p, ans_d, prompt_text=prompt_text), answers=ans_d,
        adr_mode=adr_mode, prev_spec=eff_prev, supersede_approved=supersede_approved,
    )
    if compiled.get("status") != "COMPILED":
        return compiled
    seal_p = write_intake_seal(ws_p, conv_id, brief_id, compiled, hooks_dir=hooks_dir)
    verified = verify_intake_seal(seal_p, ws_p, conv_id, expected_brief_id=brief_id)
    if verified is None:
        raise ValueError("intake_seal_self_verify_failed")
    return {**compiled, "seal_path": str(seal_p), "spec_sha256": str(verified.get("spec_sha256") or "")}
