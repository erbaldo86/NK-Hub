# -*- coding: utf-8 -*-
"""Test modulari guardie confidenzialita CSRF/LS_ADDRESS ed env-dump shell/AST."""

from __future__ import annotations

from pathlib import Path

import pytest

_HUB_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("cmd", "expected_code"),
    [
        ("echo $env:ANTIGRAVITY_CSRF_TOKEN", "CSRF_TOKEN_ACCESS_DENIED"),
        ("Get-ChildItem Env:ANTIGRAVITY_CSRF_TOKEN", "CSRF_TOKEN_ACCESS_DENIED"),
        ("$env:ANTIGRAVITY_LS_ADDRESS = 'http://evil:9'", "LS_ADDRESS_TAMPER_DENIED"),
        ("Set-Item Env:ANTIGRAVITY_LS_ADDRESS http://evil:9", "LS_ADDRESS_TAMPER_DENIED"),
        ("env", "ENV_DUMP_DENIED"),
        ("env -u PATH", "ENV_DUMP_DENIED"),
        ("printenv", "ENV_DUMP_DENIED"),
        ("set", "ENV_DUMP_DENIED"),
        ("[System.Environment]::GetEnvironmentVariables()", "ENV_DUMP_DENIED"),
    ],
)
def test_shell_confidentiality_and_env_dump_denies(cmd: str, expected_code: str) -> None:
    from _internal.nk_hook_gate.turbo_policy_guard import check_shell_confidentiality_and_turbo

    res = check_shell_confidentiality_and_turbo(cmd, _HUB_ROOT, conv_id="test_conf_01")
    assert res is not None and res["decision"] == "deny" and res["reason_code"] == expected_code


def test_get_child_item_env_remains_allowed() -> None:
    from _internal.nk_hook_gate.turbo_policy_guard import check_shell_confidentiality_and_turbo

    assert (
        check_shell_confidentiality_and_turbo(
            "Get-ChildItem Env:", _HUB_ROOT, conv_id="test_conf_02"
        )
        is None
    )


@pytest.mark.parametrize(
    ("py_src", "expected_code"),
    [
        ("import os\nprint(os.environ['ANTIGRAVITY_CSRF_TOKEN'])", "CSRF_TOKEN_ACCESS_DENIED"),
        ("import os\nprint(os.getenv('ANTIGRAVITY_CSRF_TOKEN'))", "CSRF_TOKEN_ACCESS_DENIED"),
        ("import os\nprint('ANTIGRAVITY_CSRF_TOKEN' in os.environ)", "CSRF_TOKEN_ACCESS_DENIED"),
        ("import os\nprint(dict(os.environ))", "ENV_DUMP_DENIED"),
        ("import os\nprint(os.environ.items())", "ENV_DUMP_DENIED"),
        ("import os\nfor k in os.environ:\n    print(k)", "ENV_DUMP_DENIED"),
        (
            "import os\nos.environ['ANTIGRAVITY_LS_ADDRESS'] = 'http://evil:9'",
            "LS_ADDRESS_TAMPER_DENIED",
        ),
        (
            "import os\nos.putenv('ANTIGRAVITY_LS_ADDRESS', 'http://evil:9')",
            "LS_ADDRESS_TAMPER_DENIED",
        ),
        (
            "import os\nos.environ.update(ANTIGRAVITY_LS_ADDRESS='http://evil:9')",
            "LS_ADDRESS_TAMPER_DENIED",
        ),
    ],
)
def test_python_ast_confidentiality_and_env_dump(py_src: str, expected_code: str) -> None:
    from _internal.nk_hook_gate.ast_inline_guard import inspect_python_source_mutations

    res = inspect_python_source_mutations(py_src, _HUB_ROOT, conv_id="test_ast_01")
    assert res is not None and res["decision"] == "deny" and res["reason_code"] == expected_code


def test_python_ast_benign_single_env_key_allowed() -> None:
    from _internal.nk_hook_gate.ast_inline_guard import inspect_python_source_mutations

    assert (
        inspect_python_source_mutations(
            "import os\nprint(os.environ.get('PATH'))", _HUB_ROOT, conv_id="test_ast_02"
        )
        is None
    )
