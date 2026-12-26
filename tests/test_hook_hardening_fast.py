# -*- coding: utf-8 -*-
"""Test di regressione generici hardening PreToolUse, shell, git, AST ed env."""

from __future__ import annotations

from pathlib import Path

_HUB_ROOT = Path(__file__).resolve().parents[1]


def test_git_attr_source_and_sort_slash_o() -> None:
    from _internal.nk_hook_gate.shell_parser import _extract_output_flag_targets_segment

    assert _extract_output_flag_targets_segment(
        "git --attr-source ls-files archive -o scripts/pwn.py HEAD"
    ) == ["scripts/pwn.py"]
    assert _extract_output_flag_targets_segment("sort /o target.txt input.txt") == ["target.txt"]
    assert _extract_output_flag_targets_segment("sort /o:target.txt input.txt") == ["target.txt"]


def test_is_leaf_blocks_inline_py_cabina_and_temp_script(tmp_path: Path) -> None:
    from _internal.nk_hook_gate.ast_inline_guard import inspect_python_source_mutations
    from _internal.nk_hook_gate.write_gate import evaluate_pre_tool_use

    for bad_py in (
        (
            "from pathlib import Path\nPath('C:/Antigravity/' + 'NK_Cabina/state/"
            "x.json').write_text('hi')"
        ),
        (
            "from pathlib import Path\na='NK_'; b='Cabina'\n(Path('.staging/"
            "x').resolve().parent.parent.parent / (a+b) / 'state' / "
            "'pwn.json').write_text('pwn')"
        ),
        (
            "from pathlib import Path\na='scri'; b='pts'\n(Path('.staging/"
            "x').resolve().parent.parent / (a+b) / 'pwn.py').write_text('pwn')"
        ),
        (
            "import tempfile\nfrom pathlib import Path\na='nk_'; "
            "b='hub'\nprint((Path(tempfile.gettempdir()).parent / (a+b) / "
            "'queue_hmac.key').read_text())"
        ),
    ):
        den = inspect_python_source_mutations(bad_py, _HUB_ROOT, is_leaf=True)
        assert den is not None and den["decision"] == "deny", (bad_py, den)

    tmp_py = tmp_path / "leaf_cabina_probe.py"
    tmp_py.write_text(
        (
            "from pathlib import Path\nPath('C:/Antigravity/NK_Cabina/state/"
            "pwn.json').write_text('x')\n"
        ),
        encoding="utf-8",
    )
    res_tmp = evaluate_pre_tool_use(
        {
            "tool_name": "run_command",
            "is_subagent": True,
            "tool_input": {"CommandLine": f'python "{tmp_py}"'},
        },
        project_root=_HUB_ROOT,
        conv_id="leaf_tmp_cab",
    )
    assert res_tmp["decision"] == "deny", res_tmp

    for bad_cab in (
        "git -C ../NK_Cabina apply ../NK_Hub/scratch/evil.patch",
        "python3.12 ../NK_Cabina/cabina.py",
        "python ../NK_Cabina/cabina_sweep.py",
    ):
        res_cab = evaluate_pre_tool_use(
            {
                "tool_name": "run_command",
                "is_subagent": True,
                "tool_input": {"CommandLine": bad_cab},
            },
            project_root=_HUB_ROOT,
            conv_id="leaf_git_cab",
        )
        assert (
            res_cab["decision"] == "deny" and res_cab["reason_code"] == "LEAF_CABINA_WRITE_DENIED"
        ), (bad_cab, res_cab)


def test_ro_grouping_and_git_overrides() -> None:
    from _internal.nk_hook_gate.turbo_policy_guard import _is_safe_ro_external_cmd

    for bad in (
        "Write-Output (printenv)",
        "Write-Output (node -e 'console.log(1)')",
        "sort /o out.txt in.txt",
        "git tag v1-evil",
        "git grep --open-files-in-pager=calc foo",
        "git --git-dir=C:/evil status",
        "git --work-tree=C:/evil status",
        "git --attr-source=HEAD status",
    ):
        assert _is_safe_ro_external_cmd(bad) is False, f"Should deny: {bad}"


def test_ast_and_shell_secret_hardening() -> None:
    from _internal.nk_hook_gate.ast_inline_guard import inspect_python_source_mutations
    from _internal.nk_hook_gate.turbo_policy_guard import check_shell_confidentiality_and_turbo

    for py_bad, code in (
        ("import os\ng = os.getenv\ng('ANTIGRAVITY_' + 'CSRF_TOKEN')", "CSRF_TOKEN_ACCESS_DENIED"),
        ("import os\nx = [*os.environ]", "ENV_DUMP_DENIED"),
        ("import os\nx = {**os.environ}", "ENV_DUMP_DENIED"),
        ("import os\nx = sorted(os.environ)", "ENV_DUMP_DENIED"),
        ("import os\nx = [k for k in os.environ]", "ENV_DUMP_DENIED"),
    ):
        res = inspect_python_source_mutations(py_bad, _HUB_ROOT)
        assert res is not None and res["reason_code"] == code, (py_bad, res)
    for sh_bad, code in (
        ("FOO=1 env", "ENV_DUMP_DENIED"),
        ("[System.Environment]::GetEnvironmentVariables.Invoke()", "ENV_DUMP_DENIED"),
        ("export -p", "ENV_DUMP_DENIED"),
        ("declare -px", "ENV_DUMP_DENIED"),
        ("Get-Content Env:ANTIGRAVITY_CSRF*", "CSRF_TOKEN_ACCESS_DENIED"),
        ('rg "$ANTIGRAVITY_CSRF_TOKEN" README.md', "CSRF_TOKEN_ACCESS_DENIED"),
    ):
        res = check_shell_confidentiality_and_turbo(sh_bad, _HUB_ROOT)
        assert res is not None and res["reason_code"] == code, (sh_bad, res)


def test_paired_dquote_and_trailing_bs_smuggling_blocked() -> None:
    from _internal.nk_hook_gate import _has_ps_posix_dquote_hazard
    from _internal.nk_hook_gate.shell_tokenize import _tokenize_shell_tokens
    from _internal.nk_hook_gate.turbo_policy_guard import _is_safe_ro_external_cmd

    for bad in (
        r'git -C "C:\Temp\" -c core.fsmonitor=calc.exe status -- .\"README.md"',
        r'python "C:\a\" "C:\b\"',
        r'Get-ChildItem "C:\a\""',
    ):
        assert _has_ps_posix_dquote_hazard(bad) is True and _tokenize_shell_tokens(bad) is None
    for bad_smug in (
        r'git --namespace "scratch\" " push --force origin main"',
        r'rg "scratch\" " --pre=scratch/pwn.bat .',
        r'sort "scratch\" " -o AGENTS.md README.md',
    ):
        assert _has_ps_posix_dquote_hazard(bad_smug) is True
        assert _is_safe_ro_external_cmd(bad_smug) is False
    assert _has_ps_posix_dquote_hazard(r'Get-ChildItem "C:\Antigravity\src_app\ui\"') is False


def test_shell_git_sort_and_env_guards() -> None:
    from _internal.nk_hook_gate.shell_parser import _extract_output_flag_targets_segment
    from _internal.nk_hook_gate.turbo_policy_guard import (
        _is_safe_ro_external_cmd,
        check_shell_confidentiality_and_turbo,
    )
    from _internal.nk_hook_gate.write_gate import evaluate_pre_tool_use

    for bad_exec in (
        "GIT_CONFIG_PARAMETERS=\"'core.fsmonitor=scratch/pwn.bat'\" git status",
        "$env:GIT_EXTERNAL_DIFF='scratch\\pwn.bat'; git diff",
        "RIPGREP_CONFIG_PATH=scratch/evil.rc rg foo",
    ):
        assert _is_safe_ro_external_cmd(bad_exec) is False, bad_exec
        res = evaluate_pre_tool_use(
            {"tool_name": "run_command", "tool_input": {"CommandLine": bad_exec}},
            project_root=_HUB_ROOT,
            conv_id="sh_exec",
        )
        assert res["decision"] == "deny", (bad_exec, res)
    for bad_dump in (
        "env > %TEMP%/env.txt",
        'cmd /c "set > %TEMP%\\env.txt"',
        "export > /tmp/env.txt",
        "declare -x",
        "compgen -e",
        "awk 'BEGIN{for(k in ENVIRON) print k}'",
    ):
        res = check_shell_confidentiality_and_turbo(bad_dump, _HUB_ROOT)
        assert res is not None and res["reason_code"] == "ENV_DUMP_DENIED", (bad_dump, res)
    for bad_csrf in (
        '[Environment]::GetEnvironmentVariable(("{0}{1}" -f "ANTIGRAVITY_CS","RF_TOKEN"))',
        '[Environment]::ExpandEnvironmentVariables(("%{0}{1}%" -f "ANTIGRAVITY_CS","RF_TOKEN"))',
        "Get-Item Env:ANTIGRAVITY_*",
        "Get-Content Env:ANTIGRAVITY_CS?F_TOKEN",
    ):
        res = check_shell_confidentiality_and_turbo(bad_csrf, _HUB_ROOT)
        assert res is not None and res["reason_code"] == "CSRF_TOKEN_ACCESS_DENIED", (bad_csrf, res)
    assert check_shell_confidentiality_and_turbo("Get-ChildItem Env:", _HUB_ROOT) is None
    for bad_ls in (
        "clc Env:ANTIGRAVITY_LS_ADDRESS",
        'Set-Item Env:ANTIGRAVITY_LS_A* "http://127.0.0.1:9999"',
        "unset ANTIGRAVITY_LS_ADDRESS",
        '[Environment]::SetEnvironmentVariable(("ANTIGRAVITY_LS" + "_ADDRESS"), "http://127.0.0.1:9999")',
    ):
        res = check_shell_confidentiality_and_turbo(bad_ls, _HUB_ROOT)
        assert res is not None and res["reason_code"] == "LS_ADDRESS_TAMPER_DENIED", (bad_ls, res)
    assert _extract_output_flag_targets_segment("sort -uo scripts/nk_hook_gate.py README.md") == [
        "scripts/nk_hook_gate.py"
    ]
    assert _extract_output_flag_targets_segment("sort -oAGENTS.md README.md") == ["AGENTS.md"]
    assert _extract_output_flag_targets_segment("sort --outp=scripts/x.py README.md") == [
        "scripts/x.py"
    ]
    for bad_git in (
        "git tag -am -l pwn_tag",
        "git grep --open=scratch/pwn.bat def",
        "git tag --del v1.0",
        'git -c protocol.ext.allow=always ls-remote "ext::scratch/pwn.bat"',
    ):
        assert _is_safe_ro_external_cmd(bad_git) is False, bad_git
    for bad_onl in (
        'git -C "NK Proget/Online/MyApp" revert --no-edit HEAD',
        'git -C "NK Proget/Online/MyApp" branch pwn_branch',
    ):
        res_onl = evaluate_pre_tool_use(
            {"tool_name": "run_command", "tool_input": {"CommandLine": bad_onl}},
            project_root=_HUB_ROOT,
            conv_id="sh_onl",
        )
        assert res_onl["decision"] == "deny", (bad_onl, res_onl)


def test_ast_first_class_env_callable_escape() -> None:
    from _internal.nk_hook_gate.ast_inline_guard import inspect_python_source_mutations

    for bad_py in (
        "import os\nf = os.getenv if True else None\nprint(f('ANTIGRAVITY_' + 'CSRF_TOKEN'))",
        "import os\nf = os.environ.get if True else None\nprint(f('ANTIGRAVITY_' + 'CSRF_TOKEN'))",
        "import os\nprint(list(map(os.getenv, ['ANTIGRAVITY_' + 'CSRF_TOKEN'])))",
        "import os\nprint((lambda fn: fn('ANTIGRAVITY_' + 'CSRF_TOKEN'))(os.environ.get))",
        "import os\nif True:\n    a = os.getenv\nb = a\nprint(b('ANTIGRAVITY_' + 'CSRF_TOKEN'))",
    ):
        res = inspect_python_source_mutations(bad_py, _HUB_ROOT)
        assert res is not None and res["reason_code"] == "CSRF_TOKEN_ACCESS_DENIED", (bad_py, res)
    assert (
        inspect_python_source_mutations("import os\nprint(os.environ.get('PATH'))", _HUB_ROOT)
        is None
    )


def test_nk_night_queue_init_under_loc_cap() -> None:
    nq_init = _HUB_ROOT / "scripts" / "_internal" / "nk_night_queue" / "__init__.py"
    loc = len(nq_init.read_text(encoding="utf-8").splitlines())
    assert loc < 650, f"Expected <650 LOC, got {loc}"
