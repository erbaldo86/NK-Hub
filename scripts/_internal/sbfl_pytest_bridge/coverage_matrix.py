"""Matrice binaria di copertura per sbfl_pytest_bridge."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Sequence

from _internal.sbfl_pytest_bridge import _ensure_staging_pkg

_ensure_staging_pkg(Path(__file__).resolve().parent)

from _internal.sbfl_pytest_bridge.models import CoverageRecord, SpectrumCounts


class CoverageMatrix:
    """Matrice binaria di copertura A e vettore degli esiti e."""

    def __init__(
        self,
        statements: Sequence[str],
        test_ids: Sequence[str],
        matrix: Sequence[Sequence[int]],
        outcomes: Sequence[int],
    ) -> None:
        if len(test_ids) != len(matrix) or len(test_ids) != len(outcomes):
            raise ValueError(
                f"Row mismatch: test_ids={len(test_ids)}, matrix={len(matrix)}, outcomes={len(outcomes)}"
            )
        num_cols = len(statements)
        for idx, row in enumerate(matrix):
            if len(row) != num_cols:
                raise ValueError(
                    f"Column mismatch in row {idx}: expected {num_cols}, got {len(row)}"
                )
            for val in row:
                if val not in (0, 1):
                    raise ValueError(
                        f"Matrix elements must be binary (0 or 1), found {val}"
                    )
        for out in outcomes:
            if out not in (0, 1):
                raise ValueError(
                    f"Outcome elements must be binary (0=PASS, 1=FAIL), found {out}"
                )

        self._statements = list(statements)
        self._test_ids = list(test_ids)
        self._matrix = [list(r) for r in matrix]
        self._outcomes = list(outcomes)

        self._stmt_to_col: Dict[str, int] = {
            stmt: i for i, stmt in enumerate(self._statements)
        }
        self._test_to_row: Dict[str, int] = {
            t_id: i for i, t_id in enumerate(self._test_ids)
        }

    @property
    def statements(self) -> List[str]:
        return list(self._statements)

    @property
    def test_ids(self) -> List[str]:
        return list(self._test_ids)

    @property
    def num_tests(self) -> int:
        return len(self._test_ids)

    @property
    def num_statements(self) -> int:
        return len(self._statements)

    @property
    def matrix(self) -> List[List[int]]:
        return [list(r) for r in self._matrix]

    @property
    def outcomes(self) -> List[int]:
        return list(self._outcomes)

    @classmethod
    def from_records(cls, records: Sequence[CoverageRecord]) -> CoverageMatrix:
        """Costruisce la matrice di copertura dai CoverageRecord forniti."""
        all_stmts_set = set()
        for rec in records:
            all_stmts_set.update(rec.executed_statements)
        statements = sorted(all_stmts_set)

        test_ids = [rec.test_id for rec in records]
        outcomes = [1 if not rec.passed else 0 for rec in records]

        stmt_to_idx = {stmt: idx for idx, stmt in enumerate(statements)}
        matrix: List[List[int]] = []

        for rec in records:
            row = [0] * len(statements)
            for stmt in rec.executed_statements:
                if stmt in stmt_to_idx:
                    row[stmt_to_idx[stmt]] = 1
            matrix.append(row)

        return cls(
            statements=statements,
            test_ids=test_ids,
            matrix=matrix,
            outcomes=outcomes,
        )

    def get_spectrum(self, statement: str) -> SpectrumCounts:
        """Calcola (n_ef, n_ep, n_nf, n_np) per una specifica istruzione."""
        if statement not in self._stmt_to_col:
            raise KeyError(f"Statement '{statement}' not found in coverage matrix")

        col_idx = self._stmt_to_col[statement]
        n_ef = 0
        n_ep = 0
        n_nf = 0
        n_np = 0

        for row_idx in range(self.num_tests):
            executed = self._matrix[row_idx][col_idx] == 1
            failed = self._outcomes[row_idx] == 1

            if executed and failed:
                n_ef += 1
            elif executed and not failed:
                n_ep += 1
            elif not executed and failed:
                n_nf += 1
            else:
                n_np += 1

        return SpectrumCounts(n_ef=n_ef, n_ep=n_ep, n_nf=n_nf, n_np=n_np)
