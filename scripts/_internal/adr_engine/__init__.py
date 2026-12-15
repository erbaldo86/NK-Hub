# -*- coding: utf-8 -*-
"""Pacchetto interno Dual-Track ADR Engine pure-stdlib (-I -S) per NK Hub Generation."""

from __future__ import annotations

from _internal.adr_engine.chain_and_prompt import (
    GENESIS_SHA256,
    adr_epoch8,
    build_adr_entry_markdown,
    build_adr_passive_summary,
    compute_adr_event_sha256,
    format_clade_with_adr_epoch,
    parse_decisions_md,
    sanitize_adr_for_prompt,
    verify_append_only_transition,
    verify_decisions_chain,
)
from _internal.adr_engine.invariants import evaluate_adr_invariants, main

__all__ = [
    "GENESIS_SHA256",
    "adr_epoch8",
    "build_adr_entry_markdown",
    "build_adr_passive_summary",
    "compute_adr_event_sha256",
    "evaluate_adr_invariants",
    "format_clade_with_adr_epoch",
    "main",
    "parse_decisions_md",
    "sanitize_adr_for_prompt",
    "verify_append_only_transition",
    "verify_decisions_chain",
]
