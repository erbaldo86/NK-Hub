# -*- coding: utf-8 -*-
"""Fakes sovrani pure-stdlib per i test Grid-7 (Zero-Mock)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class FakeSubprocessResult:
    """Risultato simulato pure-stdlib di subprocess.run."""

    returncode: int = 0
    stdout: str = ""
    stderr: str = ""
    args: Tuple[str, ...] = ()


def make_qbm_12_metrics(
    tests: int = 100,
    comb: float = 90.0,
    stmt: float = 90.0,
    branch: float = 80.0,
    duration_s: float = 4.2,
    failed: int = 0,
    skipped: int = 0,
    skills: int = 6,
    *,
    include_skills: bool = False,
) -> Dict[str, Any]:
    """Costruisce il payload canonico a 12 chiavi per Quality Baseline Manager."""
    passed = max(0, tests - failed - skipped)
    pass_rate = round((passed / tests) * 100.0, 2) if tests > 0 else 0.0
    payload: Dict[str, Any] = {
        "total_golden_tests": tests,
        "unit_tests_total": tests,
        "unit_tests_passed": passed,
        "unit_tests_pass_pct": pass_rate,
        "pass_rate_pct": pass_rate,
        "failed_tests": failed,
        "tests_skipped": skipped,
        "pytest_duration_s": duration_s,
        "statement_coverage_pct": stmt,
        "true_branch_coverage_pct": branch,
        "combined_coverage_pct": comb,
        "sast_critical_violations": 0,
    }
    if include_skills:
        payload["skills_audited"] = skills
    return payload


class FakeQbmRunner:
    """Runner fake pure-stdlib per measure_live_pytest_metrics."""

    def __init__(
        self,
        metrics: Optional[Dict[str, Any]] = None,
        *,
        fail_mode: bool = False,
    ) -> None:
        self.metrics: Dict[str, Any] = (
            dict(metrics) if metrics is not None else make_qbm_12_metrics()
        )
        self.fail_mode: bool = fail_mode
        self.calls: List[Dict[str, Any]] = []

    def __call__(
        self,
        workspace_root: Any = None,
        with_coverage: bool = False,
        include_staging: bool = False,
        lane_id: Optional[str] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Registra la chiamata e restituisce metriche QBM deterministiche."""
        self.calls.append(
            {
                "workspace_root": workspace_root,
                "with_coverage": with_coverage,
                "include_staging": include_staging,
                "lane_id": lane_id,
                **kwargs,
            }
        )
        if self.fail_mode:
            return {"unit_tests_passed": 0, "failed_tests": 1, "pass_rate_pct": 0.0}
        return dict(self.metrics)


class FakeWorkspaceBuilder:
    """Builder pure-stdlib di workspace Hub, External App e Online RO."""

    @staticmethod
    def make_hub(root: Path) -> Path:
        """Crea i marcatori minimi di un repository HUB_SOVEREIGN in root."""
        for rel in (
            ".agents/skills",
            "nk_genome",
            "scripts",
            "tests",
            "nk_tracking",
        ):
            (root / rel).mkdir(parents=True, exist_ok=True)
        (root / "scripts" / "tensor_rsi.py").write_text("X = 1\n", encoding="utf-8")
        return root

    @staticmethod
    def make_external_app(
        root: Path,
        name: str = "MySaas",
        tsconfig: Optional[Dict[str, Any]] = None,
    ) -> Path:
        """Crea un progetto EXTERNAL_APP sotto NK Proget/Locale/<name>."""
        app_root = root / "NK Proget" / "Locale" / name
        (app_root / "src").mkdir(parents=True, exist_ok=True)
        if tsconfig is not None:
            (app_root / "tsconfig.json").write_text(
                json.dumps(tsconfig), encoding="utf-8"
            )
        return app_root

    @staticmethod
    def make_online_ro(root: Path, name: str = "Rel1") -> Path:
        """Crea una directory ONLINE_READONLY sotto NK Proget/Online/<name>."""
        online_root = root / "NK Proget" / "Online" / name
        (online_root / "src_app").mkdir(parents=True, exist_ok=True)
        return online_root
