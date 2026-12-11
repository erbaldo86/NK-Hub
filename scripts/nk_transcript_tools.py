#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Strumenti forensi per transcript, FSM evidenze, STE100 SSOT e prompt linter di NK Hub Generation 1.0.0-Generation.
Modulo: scripts/nk_transcript_tools.py.
@domain_id: DOM-04
"""

from __future__ import annotations

import importlib
import os
import sys
from typing import Any, Dict, List, Optional, Sequence

_SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
_PARENT_DIR = os.path.dirname(_SCRIPT_DIR)
_GRAND_DIR = os.path.dirname(_PARENT_DIR)
_GREAT_DIR = os.path.dirname(_GRAND_DIR)
if os.path.basename(_PARENT_DIR) == ".staging":
    _PROD_SCRIPTS_DIR = os.path.join(_GRAND_DIR, "scripts")
elif os.path.basename(_GRAND_DIR) == "lanes" and os.path.basename(_GREAT_DIR) == ".staging":
    _PROD_SCRIPTS_DIR = os.path.join(os.path.dirname(_GREAT_DIR), "scripts")
else:
    _PROD_SCRIPTS_DIR = _SCRIPT_DIR
_PATH_CANDS = (_PROD_SCRIPTS_DIR,) if _SCRIPT_DIR == _PROD_SCRIPTS_DIR else (_PROD_SCRIPTS_DIR, _SCRIPT_DIR)
for _cand_dir in _PATH_CANDS:
    if _cand_dir and _cand_dir not in sys.path and os.path.isdir(_cand_dir):
        sys.path.insert(0, _cand_dir)
_STG_INT_DIR = os.path.join(_SCRIPT_DIR, "_internal")
_STG_NKC_DIR = os.path.join(_STG_INT_DIR, "nk_common")
if _SCRIPT_DIR != _PROD_SCRIPTS_DIR and os.path.isdir(_STG_NKC_DIR):
    import _internal as _stg_int

    _stg_int.__path__ = [_STG_INT_DIR] + [p for p in getattr(_stg_int, "__path__", ()) if os.path.normcase(p) != os.path.normcase(_STG_INT_DIR)]
    import _internal.nk_common as _stg_nkc

    _stg_nkc.__path__ = [_STG_NKC_DIR] + [p for p in getattr(_stg_nkc, "__path__", ()) if os.path.normcase(p) != os.path.normcase(_STG_NKC_DIR)]

from _internal.nk_common import init_nk_facade, make_lazy_getattr  # noqa: E402

init_nk_facade(__file__, pkg="nk_transcript_tools")

from _internal.nk_transcript_tools import (  # noqa: E402
    check_evidence, extract_command_exit_code, is_read_file_output,
    lint_ears_requirements, lint_prompt_text,
)
from _internal.nk_transcript_tools.locate_and_compliance import (  # noqa: E402
    analyze_compliance, count_transcript_steps, discover_active_main_transcript,
    is_subagent_transcript_file, load_transcript_records, locate_transcript, parse_transcript_events,
)
from _internal.nk_transcript_tools.oracle_and_grounding import (  # noqa: E402
    classify_transcript_record, clean_tool_path, clean_tool_str, extract_tool_args, extract_tool_name,
    handle_oracle_lock, handle_report_conflict, is_user_turn_record, validate_intent_brief_id,
    verify_report_grounding, verify_ste100_compliance,
)

_INIT = "_internal.nk_transcript_tools"
_LC = "_internal.nk_transcript_tools.locate_and_compliance"
_OG = "_internal.nk_transcript_tools.oracle_and_grounding"

_LAZY_EXPORT_MAP: Dict[str, tuple[str, str]] = {
    "DIRECT_TOOLS": (_LC, "DIRECT_TOOLS"),
    "_DIRECT_TOOLS": (_LC, "_DIRECT_TOOLS"),
    "DELEGATION_TOOLS": (_LC, "DELEGATION_TOOLS"),
    "_DELEGATION_TOOLS": (_LC, "_DELEGATION_TOOLS"),
    "WRITE_BURST_TOOLS": (_LC, "WRITE_BURST_TOOLS"),
    "_WRITE_BURST_TOOLS": (_LC, "_WRITE_BURST_TOOLS"),
    "READ_FILE_TOOLS": (_LC, "READ_FILE_TOOLS"),
    "_READ_FILE_TOOLS": (_LC, "_READ_FILE_TOOLS"),
    "CANONICAL_AP_TABLE": (_INIT, "CANONICAL_AP_TABLE"),
    "EXIT_CODE_RE": (_INIT, "EXIT_CODE_RE"),
    "INTENT_BRIEF_ID_RE": (_OG, "INTENT_BRIEF_ID_RE"),
    "HALLUCINATED_SCRIPT_DENYLIST": (_INIT, "HALLUCINATED_SCRIPT_DENYLIST"),
    "_get_runtime_temp_markers": (_LC, "_get_runtime_temp_markers"),
    "_strip_claim_code_spans": (_INIT, "_strip_claim_code_spans"),
    "_extract_call_id": (_OG, "_extract_call_id"),
    "_pop_correlated_tool_call": (_OG, "_pop_correlated_tool_call"),
    "_has_missing_path_error": (_LC, "_has_missing_path_error"),
    "_inspect_record_blind_reads_and_bursts": (_LC, "_inspect_record_blind_reads_and_bursts"),
    "_classify_command_targets": (_INIT, "_classify_command_targets"),
    "_hash_target_files": (_OG, "_hash_target_files"),
    "_sha256_eol_matches": (_OG, "sha256_eol_matches"),
    "_is_explicitly_negated_script_mention": (_OG, "_is_explicitly_negated_script_mention"),
    "_collect_grounding_valid_scripts": (_OG, "_collect_grounding_valid_scripts"),
}

_lazy_getattr = make_lazy_getattr(_LAZY_EXPORT_MAP, globals(), __name__)


def __getattr__(name: str) -> Any:
    """Risolve pigramente i simboli del pacchetto _internal/nk_transcript_tools."""
    return _lazy_getattr(name)


def __dir__() -> List[str]:
    return sorted(set(globals()) | set(_LAZY_EXPORT_MAP))


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Punto di ingresso CLI delegato a _internal.nk_transcript_tools."""
    return importlib.import_module("_internal.nk_transcript_tools").main(argv)


if __name__ == "__main__":
    sys.exit(main())
