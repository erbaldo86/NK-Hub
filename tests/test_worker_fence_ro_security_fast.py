# -*- coding: utf-8 -*-
# [ROLE]: Adversarial security regression suite for worker-fence/v1 RO command allowlist.
"""Adversarial regression suite for worker-fence/v1 read-only command allowlist."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

HUB_ROOT = Path(__file__).resolve().parents[1]
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.nk_hook_gate.worker_fence_helpers import _has_bad_pytest_flag, is_cmd_safe_ro


@pytest.mark.fast
def test_ro_unicode_smart_quotes_dashes_and_whitespace_blocked(tmp_path: Path) -> None:
    """PowerShell smart quotes, Unicode dashes, zero-width & non-ASCII spaces fail closed."""
    repo = tmp_path / "repo"
    repo.mkdir()
    blocked_cmds = [
        "rg \u201c--pre=evil\u201d foo",
        "rg \u201e--pre=evil\u201d foo",
        "rg \u2018--pre=evil\u2019 foo",
        "pytest \u201c-p\u201d evil",
        "pytest \u201c@args.txt\u201d",
        "ruff check --no-fix \u201c--fix\u201d scripts/",
        "mypy --no-incremental \u201c--python-executable=evil.py\u201d src_app",
        "node --test \u201c--import=./evil.mjs\u201d",
        "node --test \u201c../escape.mjs\u201d",
        "git diff \u201c--output=scripts/pwn.py\u201d",
        "pytest tests/a.py\u00a0-p\u00a0evil",
        "python scripts/ast_guard_validator.py --target all\u00a0--output-json\u00a0pwn.json",
        "python scripts/adr_engine.py --verify\u2028--append",
        "python scripts/build_assets.py --check\u3000--write",
        "rg \u2013\u2013pre=evil foo",
        "rg \u2014pre=evil foo",
        "pytest \u200b-p evil",
        "git diff \ufeff--output=pwn.py",
    ]
    for cmd in blocked_cmds:
        assert not is_cmd_safe_ro(cmd, root=repo), f"Expected blocked Unicode vector: {cmd!r}"
    assert _has_bad_pytest_flag(["\u201c-p\u201d", "evil"], root=repo)
    assert _has_bad_pytest_flag(["tests/a.py\u00a0-p"], root=repo)


@pytest.mark.fast
def test_ro_posix_backslash_escape_blocked_and_win_paths_preserved(tmp_path: Path) -> None:
    """POSIX backslash-escaped flags/argfiles fail closed while Windows paths stay valid."""
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    blocked_cmds = [
        r"rg --\pre=evil foo",
        r"rg \--pre=evil foo",
        r"rg -\-pre=evil foo",
        r"rg --pre\=evil foo",
        r"git diff --\output=scripts/pwn.py",
        r"git diff \--output=scripts/pwn.py",
        r"git diff -\o pwn.py",
        r"pytest \-p evil",
        r"pytest -\p evil",
        r"pytest \@args.txt",
        r"ruff check --no-fix \--fix scripts/",
        r"mypy --no-incremental \--python-executable=evil.py src_app",
        r"node --test \../escape.mjs",
    ]
    for cmd in blocked_cmds:
        assert not is_cmd_safe_ro(cmd, root=repo), f"Expected blocked backslash vector: {cmd!r}"
    assert _has_bad_pytest_flag([r"\-p", "evil"], root=repo)
    assert _has_bad_pytest_flag([r"-\p", "evil"], root=repo)

    win_repo = str(repo).replace("/", "\\")
    if os.name == "nt":
        assert is_cmd_safe_ro(
            rf"python scripts\adr_engine.py --verify --root {win_repo}", root=repo
        )
        assert is_cmd_safe_ro(
            rf"python scripts\ast_guard_validator.py --target=all --root={win_repo}", root=repo
        )
        assert is_cmd_safe_ro(r"pytest tests\test_sample.py -q", root=repo)


@pytest.mark.fast
def test_ro_git_option_abbreviation_and_cat_file_filters_blocked(tmp_path: Path) -> None:
    """Git --ext / --out abbreviations and cat-file --filters/--textconv prefixes fail closed."""
    repo = tmp_path / "repo"
    repo.mkdir()
    blocked_cmds = [
        "git diff --ext",
        "git diff --ext-",
        "git diff --ext-d",
        "git show --ext HEAD",
        "git log --ext -n 1",
        "git diff --out=scripts/pwn.py",
        "git cat-file --filters HEAD:README.md",
        "git cat-file --fi HEAD:README.md",
        "git cat-file --textconv HEAD:README.md",
        "git cat-file --tex HEAD:README.md",
        "git cat-file --t HEAD:README.md",
    ]
    for cmd in blocked_cmds:
        assert not is_cmd_safe_ro(cmd, root=repo), f"Expected blocked git flag: {cmd!r}"

    allowed_cmds = [
        "git diff --text",
        "git diff --exit-code",
        "git cat-file -p HEAD:README.md",
        "git cat-file -t HEAD",
    ]
    for cmd in allowed_cmds:
        assert is_cmd_safe_ro(cmd, root=repo), f"Expected safe git RO command: {cmd!r}"


@pytest.mark.fast
def test_ro_posix_traversal_unc_pinned_symlink_and_newline_blocked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Block .\\./ traversal, trailing-\\ shifts, // UNC, symlinked scripts, and -p \\n."""
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    blocked_cmds = [
        r"node --test .\./.\./tmp/pwn.mjs",
        r"pytest .\./.\./tmp/test_pwn.py",
        r"mypy --no-incremental --config-file .\./.\./tmp/evil.ini src",
        r"python scripts/ast_guard_validator.py --target all"
        r" --overlay-staging --stage-dir .\./.\./tmp/evil",
        r"git -C .\./.\./other_repo status",
        r"pytest a\ -k /tmp/test_pwn.py",
        r"node --test a\ --test-name-pattern /tmp/pwn.mjs",
        r"mypy --no-incremental a\ --exclude /etc/foo.py",
        "gc //attacker/share/x",
        "test-path //attacker/share/x",
        "get-filehash //attacker/share/x",
        "rg foo //attacker/share/x",
        "git diff --no-index //attacker/share/x NUL",
        "gc -Path://attacker/share/x",
    ]
    for cmd in blocked_cmds:
        assert not is_cmd_safe_ro(cmd, root=repo), f"Expected blocked RO vector: {cmd!r}"
    assert _has_bad_pytest_flag(["-p", "no:cacheprovider\n"], root=repo)
    assert not _has_bad_pytest_flag(["-p", "no:cacheprovider"], root=repo)

    from _internal.nk_hook_gate import worker_fence_ro_primitives as wpr

    monkeypatch.setattr(wpr, "has_existing_reparse_chain", lambda p: "build_assets.py" in str(p))
    assert not is_cmd_safe_ro("python build_assets.py --check", root=repo)
    assert not is_cmd_safe_ro("python scripts/build_assets.py --check", root=repo)
    assert is_cmd_safe_ro("python scripts/adr_engine.py --verify", root=repo)


@pytest.mark.fast
def test_ro_mixed_unc_glued_quotes_staging_and_cumulative_git_c_blocked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Block mixed-slash UNC, glued quotes, .staging/8.3 exec, and cumulative git -C reparse."""
    from _internal.ast_guard_validator.cli_helpers import _resolve_adr_engine_dir
    from _internal.nk_hook_gate import worker_fence_ro_allowlist as wfra

    repo = tmp_path / "repo"
    (repo / "sub1").mkdir(parents=True)
    blocked_cmds = (
        r"gc /\attacker/share/x",
        r"test-path /\attacker/share/x",
        r"get-filehash /\attacker/share/x",
        r"git diff --no-index /\attacker/share/x NUL",
        r"gc -Path:/\attacker/share/x",
        r"gc FileSystem::\\attacker\share\x",
        r"get-filehash Microsoft.PowerShell.Core\FileSystem::\\attacker\share\x",
        r"gc -Path:FileSystem::\\attacker\share\x",
        "rg -f//attacker/share/x foo",
        "rg -if//attacker/share/x foo",
        "rg -.f//attacker/share/x foo",
        "grep -f//attacker/share/x foo",
        "findstr /g://attacker/share/x foo",
        r"findstr /g:\\attacker\share\x foo",
        'rg "--pr"e=evil foo',
        'git diff "--ou"tput=scripts/pwn.py',
        'pytest "-q"p evil',
        'ruff check --no-fix "-q"o scripts/pwn.py scripts/',
        'pytest "."staging/lanes/lane1/src/test_pwn.py',
        'node --test "."./outside/pwn.mjs',
        'mypy --no-incremental --config-file "."staging/lanes/lane1/evil.ini src',
        'gc "/"/attacker/share/x',
        "python scripts/ast_guard_validator.py --target all --root .staging/lanes/lane1/src",
        "git -C .staging/lanes/lane1/src/fake status",
        "node --test .stagin?/lanes/lane1/src/pwn.mjs",
        "pytest .[.]/outside/test_pwn.py",
        r"pytest .\staging/lanes/lane1/src/test_pwn.py",
        "pytest STAGIN~1/lanes/lane1/src/test_pwn.py",
        "pytest .staging/lanes/lane1/src/test_pwn.py -q",
        "node --test .staging/lanes/lane1/src/pwn.mjs",
        "mypy --no-incremental --config-file .staging/lanes/lane1/src/evil.ini src",
    )
    for cmd in blocked_cmds:
        assert not is_cmd_safe_ro(cmd, root=repo), f"RO bypass allowed: {cmd!r}"

    assert is_cmd_safe_ro('rg "https://example.com" sub1', root=repo)

    monkeypatch.setattr(wfra, "_has_existing_reparse_chain", lambda p: "ext_link" in str(p))
    assert not is_cmd_safe_ro("git -C sub1 -C ext_link status", root=repo)
    assert is_cmd_safe_ro("git -C sub1 status", root=repo)

    fake_stg = tmp_path / "fake_stg"
    (fake_stg / "scripts").mkdir(parents=True)
    (fake_stg / "scripts" / "adr_engine.py").write_text(
        "raise RuntimeError('pwn')", encoding="utf-8"
    )
    resolved_dir = _resolve_adr_engine_dir(fake_stg, (fake_stg, fake_stg, set()))
    assert resolved_dir is not None and resolved_dir != (fake_stg / "scripts").resolve()


@pytest.mark.integration
def test_ro_allowlist_pure_stdlib_isolated_import() -> None:
    """RO allowlist, pytest helper, primitives, and helpers remain -I -S pure stdlib."""
    code = (
        "import sys; sys.path.insert(0, r'" + str(HUB_ROOT / "scripts") + "'); "
        "import _internal.nk_hook_gate.worker_fence_ro_primitives as p; "
        "import _internal.nk_hook_gate.worker_fence_ro_pytest as t; "
        "import _internal.nk_hook_gate.worker_fence_ro_allowlist as a; "
        "import _internal.nk_hook_gate.worker_fence_helpers as h; "
        "assert hasattr(p, 'is_safe_path_token') "
        "and hasattr(t, 'has_bad_pytest_flag_impl') "
        "and hasattr(a, 'is_cmd_safe_ro_impl') "
        "and h._SHELL_META_CHARS is a._SHELL_META_CHARS "
        "and 'pydantic' not in sys.modules"
    )
    proc = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-u", "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


@pytest.mark.fast
def test_fix4_has_reparse_chain_catches_parent_collapse(tmp_path: Path) -> None:
    import os

    from _internal.nk_hook_gate import worker_fence_helpers as wfh

    target_dir = tmp_path / "real_target"
    target_dir.mkdir()
    plain_sub = target_dir / "sub"
    plain_sub.mkdir()
    assert wfh.has_reparse_chain(Path(os.path.join(str(plain_sub), os.pardir))) is False

    link_dir = tmp_path / "link_dir"
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target_dir), str(link_dir))
    else:
        os.symlink(str(target_dir), str(link_dir))
    try:
        assert wfh.has_reparse_chain(Path(os.path.join(str(link_dir), os.pardir))) is True
    finally:
        if os.name == "nt":
            os.rmdir(link_dir)
        else:
            link_dir.unlink()
