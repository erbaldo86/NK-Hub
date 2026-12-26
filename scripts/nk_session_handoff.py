#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# [ROLE]: Handoff capsule generator, Template 11/12 compiler, HANDOFF_V2, and CLI facade.
"""
Generatore della capsula di handoff, compilatore Template 11/12, HANDOFF_V2 e Registry O(1)
per NK Hub Generation.
Modulo: scripts/nk_session_handoff.py.
@domain_id: DOM-05
"""

from __future__ import annotations

import importlib
import os
import sys
from typing import Any, Dict, List, Optional

_SD = os.path.dirname(os.path.realpath(__file__))
_PD = os.path.dirname(_SD)
_GD = os.path.dirname(_PD)
_PROD_SD = (
    os.path.join(_GD, "scripts")
    if os.path.basename(_PD) == ".staging"
    else (
        os.path.join(os.path.dirname(os.path.dirname(_GD)), "scripts")
        if os.path.basename(_GD) == "lanes" and os.path.basename(os.path.dirname(_GD)) == ".staging"
        else _SD
    )
)
if _PROD_SD not in sys.path and os.path.isdir(_PROD_SD):
    sys.path.insert(0, _PROD_SD)

from _boot import boot_facade  # noqa: E402

boot_facade(__file__, pkg="nk_session_handoff")
from _internal.nk_common import make_lazy_getattr  # noqa: E402

from _internal.nk_session_handoff.cli_helpers import (  # noqa: E402, F401
    generate_active_context_view,
)
from _internal.nk_session_handoff.constants import (  # noqa: E402, F401
    compile_template_11_prompt,
    compile_template_12_state_handoff,
    persist_intent_brief,
    resolve_session_tracking_dir,
)
from _internal.nk_session_handoff.handoff_engine import (  # noqa: E402, F401
    record_fsm_checkpoint,
    resume_from_anchor,
)
from _internal.nk_session_handoff.session_state import (  # noqa: E402, F401
    select_auto_checkpoint_template,
)

_C = "_internal.nk_session_handoff.constants"
_SS = "_internal.nk_session_handoff.session_state"
_TC = "_internal.nk_session_handoff"
_HE = "_internal.nk_session_handoff.handoff_engine"
_CH = "_internal.nk_session_handoff.cli_helpers"
_ES = "_internal.nk_session_handoff.ecosystem_scanner"
_RT = "_internal.nk_session_handoff.registry_taxonomy"
_RC = "_internal.nk_session_handoff.registry_core"

_LAZY_EXPORT_MAP: Dict[str, tuple[str, str]] = {
    "HANDOFF_SCHEMA_VERSION": (_C, "HANDOFF_SCHEMA_VERSION"),
    "HANDOFF_VERSION": (_C, "HANDOFF_VERSION"),
    "VERSION": (_C, "VERSION"),
    "DEFAULT_MILESTONE_ID": (_C, "DEFAULT_MILESTONE_ID"),
    "HANDOFF_V2_START_PASSIVE": (_C, "HANDOFF_V2_START_PASSIVE"),
    "HANDOFF_V2_END_PASSIVE": (_C, "HANDOFF_V2_END_PASSIVE"),
    "HANDOFF_V2_START_ACTIVE": (_C, "HANDOFF_V2_START_ACTIVE"),
    "HANDOFF_V2_END_ACTIVE": (_C, "HANDOFF_V2_END_ACTIVE"),
    "_workspace_root": (_C, "_workspace_root"),
    "_FILE_HASH_MEMO": (_C, "_FILE_HASH_MEMO"),
    "_BASELINE_MEMO": (_C, "_BASELINE_MEMO"),
    "_TRANSCRIPT_CURSOR_CACHE": (_C, "_TRANSCRIPT_CURSOR_CACHE"),
    "_dynamic_code_fence": (_C, "_dynamic_code_fence"),
    "_resolve_git_executable": (_C, "_resolve_git_executable"),
    "_discover_default_transcript": (_C, "_discover_default_transcript"),
    "compile_envelope_v2_markdown": (_C, "compile_envelope_v2_markdown"),
    "_read_baseline_data": (_SS, "_read_baseline_data"),
    "_read_baseline_tests_count": (_SS, "_read_baseline_tests_count"),
    "_read_baseline_pass_rate": (_SS, "_read_baseline_pass_rate"),
    "_state_memo_cache_path": (_SS, "_state_memo_cache_path"),
    "_prune_handoff_memo_cache": (_SS, "_prune_handoff_memo_cache"),
    "_compute_workspace_state_sha256": (_SS, "_compute_workspace_state_sha256"),
    "_sanitize_ste100_inline": (_SS, "_sanitize_ste100_inline"),
    "_hash_file_cached": (_SS, "_hash_file_cached"),
    "_compute_staging_state_sha256": (_SS, "_compute_staging_state_sha256"),
    "_atomic_commit_bytes": (_SS, "_atomic_commit_bytes"),
    "_parse_optional_turn": (_SS, "_parse_optional_turn"),
    "_has_dirty_staging_inprocess": (_SS, "_has_dirty_staging_inprocess"),
    "_check_git_dirty_fast": (_SS, "_check_git_dirty_fast"),
    "resolve_baseline_verification_source": (_SS, "resolve_baseline_verification_source"),
    "Win32NamedMutex": (_SS, "Win32NamedMutex"),
    "Win32LockTimeoutError": ("_internal.nk_session_handoff.cli", "Win32LockTimeoutError"),
    "Win32LockError": ("_internal.nk_session_handoff.cli", "Win32LockError"),
    "_format_safe_capsule_lines": (_TC, "_format_safe_capsule_lines"),
    "_coerce_non_bool_int": (_TC, "_coerce_non_bool_int"),
    "_extract_actual_tokens_from_record": (_TC, "_extract_actual_tokens_from_record"),
    "_is_compaction_checkpoint_record": (_TC, "_is_compaction_checkpoint_record"),
    "_eval_transcript_line": (_TC, "_eval_transcript_line"),
    "_inspect_transcript_fast": (_TC, "_inspect_transcript_fast"),
    "_read_transcript_summary_fast": (_TC, "_read_transcript_summary_fast"),
    "extract_transcript_telemetry_v2": (_TC, "extract_transcript_telemetry_v2"),
    "serialize_handoff_v2": (_HE, "serialize_handoff_v2"),
    "build_handoff_manifest_v1": (_HE, "build_handoff_manifest_v1"),
    "record_idle_checkpoint_anchor": (_HE, "record_idle_checkpoint_anchor"),
    "record_wave_dispatch_anchor": (_HE, "record_wave_dispatch_anchor"),
    "resolve_hub_and_project_roots": (_ES, "resolve_hub_and_project_roots"),
    "discover_ecosystem_repos": (_ES, "discover_ecosystem_repos"),
    "resolve_session_start_ns": (_ES, "resolve_session_start_ns"),
    "walk_staging_entries_recursive": (_ES, "walk_staging_entries_recursive"),
    "extract_patch_notes_head": (_ES, "extract_patch_notes_head"),
    "scan_ecosystem_snapshots": (_ES, "scan_ecosystem_snapshots"),
    "_collect_staging_relative_files": (_CH, "_collect_staging_relative_files"),
    "_read_latest_handoff_state": (_CH, "_read_latest_handoff_state"),
    "_format_handoff_list_field": (_CH, "_format_handoff_list_field"),
    "_build_active_context_delta_lines": (_CH, "_build_active_context_delta_lines"),
    "subprocess": (_SS, "subprocess"),
    "locate_transcript": ("_internal.nk_session_handoff.cli", "locate_transcript"),
    "lint_prompt_text": ("_internal.nk_session_handoff.cli", "lint_prompt_text"),
    "NKRegistryIndexer": (_RC, "NKRegistryIndexer"),
    "CRIT01_FORBIDDEN_TOOLS": (_RT, "CRIT01_FORBIDDEN_TOOLS"),
    "FORBIDDEN_PHANTOM_MCP_TOOLS": (_RT, "FORBIDDEN_PHANTOM_MCP_TOOLS"),
    "DOMAIN_TAXONOMY": (_RT, "DOMAIN_TAXONOMY"),
    "NATIVE_AGENT_DOMAIN_MAP": (_RT, "NATIVE_AGENT_DOMAIN_MAP"),
}

_lazy_getattr = make_lazy_getattr(_LAZY_EXPORT_MAP, globals(), __name__)


def __getattr__(name: str) -> Any:
    """Risolve pigramente i simboli del pacchetto _internal/nk_session_handoff."""
    return _lazy_getattr(name)


def __dir__() -> List[str]:
    return sorted(set(globals()) | set(_LAZY_EXPORT_MAP))


def main(argv: Optional[List[str]] = None) -> int:
    """Punto di ingresso CLI delegato a _internal.nk_session_handoff.cli."""
    return importlib.import_module("_internal.nk_session_handoff.cli").main(argv)


__all__ = [
    "CRIT01_FORBIDDEN_TOOLS",
    "DEFAULT_MILESTONE_ID",
    "DOMAIN_TAXONOMY",
    "FORBIDDEN_PHANTOM_MCP_TOOLS",
    "HANDOFF_SCHEMA_VERSION",
    "HANDOFF_V2_END_ACTIVE",
    "HANDOFF_V2_END_PASSIVE",
    "HANDOFF_V2_START_ACTIVE",
    "HANDOFF_V2_START_PASSIVE",
    "HANDOFF_VERSION",
    "NATIVE_AGENT_DOMAIN_MAP",
    "NKRegistryIndexer",
    "VERSION",
    "Win32LockError",
    "Win32LockTimeoutError",
    "Win32NamedMutex",
    "build_handoff_manifest_v1",
    "compile_envelope_v2_markdown",
    "compile_template_11_prompt",
    "compile_template_12_state_handoff",
    "discover_ecosystem_repos",
    "extract_patch_notes_head",
    "extract_transcript_telemetry_v2",
    "generate_active_context_view",
    "lint_prompt_text",
    "locate_transcript",
    "main",
    "persist_intent_brief",
    "record_fsm_checkpoint",
    "record_idle_checkpoint_anchor",
    "record_wave_dispatch_anchor",
    "resolve_baseline_verification_source",
    "resolve_hub_and_project_roots",
    "resolve_session_start_ns",
    "resolve_session_tracking_dir",
    "resume_from_anchor",
    "scan_ecosystem_snapshots",
    "select_auto_checkpoint_template",
    "serialize_handoff_v2",
    "subprocess",
    "walk_staging_entries_recursive",
]


if __name__ == "__main__":
    sys.exit(main())
