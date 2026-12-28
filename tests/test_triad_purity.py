# -*- coding: utf-8 -*-
"""Dual AST + regex purity gate enforcing zero external orchestrator leakage in NK_Hub."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import List, Tuple

HUB_ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_RULES: Tuple[Tuple[str, str], ...] = (
    ("autopilot", r"(?i)autopilot"),
    ("ap_capsule", r"(?i)ap_capsule"),
    ("ap_bridge", r"(?i)ap_bridge"),
    ("w1_autopilot", r"(?i)w1_autopilot"),
    ("nk_cabina_connector", r"(?i)nk_cabina_connector"),
)


def _ast_symbols_and_strings(source: str) -> List[Tuple[str, int, str]]:
    items: List[Tuple[str, int, str]] = []
    tree = ast.parse(source)
    for node in ast.walk(tree):
        lineno = int(getattr(node, "lineno", 0) or 0)
        if isinstance(node, ast.Import):
            items.extend(("import", lineno, a.name) for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            items.append(("import_from", lineno, node.module or ""))
            items.extend(("import_alias", lineno, a.name) for a in node.names)
        elif isinstance(node, ast.Name):
            items.append(("name", lineno, node.id))
        elif isinstance(node, ast.Attribute):
            items.append(("attr", lineno, node.attr))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            items.append(("def", lineno, node.name))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            items.append(("str", lineno, node.value))
    return items


def _scan_text(text: str, rel_path: str, is_py: bool) -> List[str]:
    hits: List[str] = []
    for label, pat in FORBIDDEN_RULES:
        rx = re.compile(pat)
        hits.extend(
            f"{rel_path}:{i} [regex:{label}] {ln.strip()[:80]}"
            for i, ln in enumerate(text.splitlines(), start=1)
            if rx.search(ln)
        )
        if is_py:
            hits.extend(
                f"{rel_path}:{ln_no} [ast:{kind}:{label}] {val[:80]}"
                for kind, ln_no, val in _ast_symbols_and_strings(text)
                if rx.search(val)
            )
    return hits


EXTRA_PURITY_FILES: Tuple[str, ...] = (
    ".github/workflows/ci.yml",
    "ruff.toml",
    "README.md",
    "README.it.md",
)


def _iter_purity_targets() -> List[Path]:
    targets: List[Path] = []
    for base in ("scripts", ".agents", ".githooks"):
        for fp in sorted((HUB_ROOT / base).rglob("*")):
            if not fp.is_file() or "__pycache__" in fp.parts:
                continue
            if fp.suffix.lower() in (".py", ".md", ".json") or (
                base == ".githooks" and fp.suffix == ""
            ):
                targets.append(fp)
    targets.extend(HUB_ROOT / rel for rel in EXTRA_PURITY_FILES)
    targets.extend(fp for fp in sorted((HUB_ROOT / "nk_genome").rglob("*.md")) if fp.is_file())
    return targets


def test_nkhub_triad_purity_zero_hits() -> None:
    hits: List[str] = []
    for fp in _iter_purity_targets():
        rel = fp.relative_to(HUB_ROOT).as_posix()
        hits.extend(
            _scan_text(
                fp.read_text(encoding="utf-8-sig", errors="replace"),
                rel,
                is_py=(fp.suffix.lower() == ".py"),
            )
        )
    assert hits == [], "NK_Hub Triad purity violations:\n" + "\n".join(hits[:40])


def test_nkhub_triad_purity_mutation_self_test() -> None:
    synth = "import ap_capsule_state\nx = 'ap_bridge w1_autopilot nk_cabina_connector Autopilot'\n"
    hits = _scan_text(synth, "<synthetic>", is_py=True)
    labels = {h.split(":")[-1].split("]")[0] for h in hits}
    assert {"autopilot", "ap_capsule", "ap_bridge", "w1_autopilot", "nk_cabina_connector"} <= labels
