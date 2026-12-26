# [ROLE]: Zero-Mock branch tests for shell_backtick_parens and hooks_canary_validator.
"""Zero-Mock unit and branch tests for shell_backtick_parens and hooks_canary_validator."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast


def _ensure_scripts_path() -> None:
    for anc in Path(__file__).resolve().parents:
        cand = anc / "scripts"
        if (cand / "_internal").is_dir():
            s = str(cand)
            if s not in sys.path:
                sys.path.insert(0, s)
            return


_ensure_scripts_path()

from _internal.nk_hook_gate import shell_backtick_parens as sbp
from _internal.win32_2pc_engine import hooks_canary_validator as hcv
from _internal.win32_2pc_engine.constants import TwoPhaseCommitError


def test_shell_backtick_detection_deobf_and_comments() -> None:
    assert sbp._has_unquoted_ps_backtick_obfuscation("echo ok") is False
    assert sbp._has_unquoted_ps_backtick_obfuscation("g`it status") is True
    assert sbp._has_unquoted_ps_backtick_obfuscation("echo 'g`it' \"a`b\"") is False
    assert sbp._has_unquoted_ps_backtick_obfuscation("echo ok # cmt\ng`it status") is True

    assert sbp._deobfuscate_ps_backticks("g`it status") == "git status"
    assert sbp._deobfuscate_ps_backticks("echo 'k`eep' g`it") == "echo 'k`eep' git"
    assert sbp._deobfuscate_ps_backticks("echo `\nworld") == "echo  world"
    assert sbp._deobfuscate_ps_backticks("echo ok # keep`cmt") == "echo ok # keep`cmt"

    stripped = sbp._strip_ps_comments_pass("echo 1 <# block #> ; echo 2 # tail\necho 3")
    assert "block" not in stripped and "tail" not in stripped and "echo 3" in stripped


def test_shell_backtick_quotes_parens_and_top_level_args() -> None:
    assert sbp._extract_leading_quoted('"hello \\"world\\"" && echo') == 'hello \\"world\\"'
    assert sbp._extract_leading_quoted("'it''s ok' | sort") == "it''s ok"
    assert sbp._extract_leading_quoted('"unclosed') == ""
    assert sbp._clean_wrapped_inner('\\"{ Get-Date }\\"') == "Get-Date"

    assert sbp._extract_balanced_parens("fn(a, (b, 'c)d')) rest", 2) == ("a, (b, 'c)d')", 17)
    assert sbp._extract_balanced_parens("fn(unclosed", 2) is None
    assert sbp._extract_balanced_parens("no_paren", 0) is None

    assert sbp._split_top_level_args('a, (b, c), [1, 2], {"k": "v,w"}, \'x,y\'') == [
        "a",
        "(b, c)",
        "[1, 2]",
        '{"k": "v,w"}',
        "'x,y'",
    ]
    unq: list[str] = []
    nxt, st_q = sbp._step_quoted_tok_char('"a\\"b`c"', 1, 8, '"', unq)
    assert (nxt, st_q, unq) == (2, '"', ["a"])
    nxt2, st_q2 = sbp._step_quoted_tok_char('"a\\"b`c"', 2, 8, '"', unq)
    assert (nxt2, st_q2, unq) == (4, '"', ["a", '"'])


def test_hooks_canary_valid_pre_post_and_tamper_blocks() -> None:
    good_hooks = {
        "nk-gate": {
            "enabled": True,
            "PreToolUse": [
                {
                    "matcher": "*",
                    "command": "python -I -S scripts/nk_hook_gate.py --event PreToolUse",
                },
                {
                    "matcher": "read_file|grep_search",
                    "command": "python -I -S scripts/nk_hook_gate.py --ro-only --event PreToolUse",
                },
            ],
            "PreInvocation": [
                {
                    "command": (
                        "python -I -S scripts/nk_hook_gate.py pre-invocation --event PreInvocation"
                    )
                }
            ],
            "PostToolUse": [
                {
                    "command": (
                        "python -I -S scripts/nk_hook_gate.py post-tool-use --event PostToolUse"
                    )
                }
            ],
        }
    }
    raw_ok = json.dumps(good_hooks).encode("utf-8")
    hcv._assert_hooks_json_preserves_pretooluse([(None, hcv._HOOKS_JSON_REL, None, raw_ok)])
    assert hcv._has_ro_or_catchall_matcher(good_hooks["nk-gate"]["PreToolUse"]) is True

    with pytest.raises(TwoPhaseCommitError, match="eliminazione"):
        hcv._assert_hooks_json_preserves_pretooluse([], [(hcv._HOOKS_JSON_REL,)])
    with pytest.raises(TwoPhaseCommitError, match="JSON non valido"):
        hcv._assert_hooks_json_preserves_pretooluse([(None, hcv._HOOKS_JSON_REL, None, b"{bad")])

    # --ro-only on write_file matcher is forbidden
    bad_ro_write = json.dumps(
        {
            "PreToolUse": [
                {
                    "matcher": "write_file|edit_file|run_command",
                    "command": "python scripts/nk_hook_gate.py --ro-only --event PreToolUse",
                }
            ]
        }
    ).encode("utf-8")
    with pytest.raises(TwoPhaseCommitError, match="--ro-only"):
        hcv._assert_hooks_json_preserves_pretooluse(
            [(None, hcv._HOOKS_JSON_REL, None, bad_ro_write)]
        )

    # Missing PostToolUse command or shadow flag blocked
    bad_post = json.loads(raw_ok)
    bad_post["nk-gate"]["PostToolUse"] = [{"command": "python scripts/nk_hook_gate.py --shadow"}]
    with pytest.raises(TwoPhaseCommitError, match="POSTTOOLUSE"):
        hcv._assert_hooks_json_preserves_pretooluse(
            [(None, hcv._HOOKS_JSON_REL, None, json.dumps(bad_post).encode("utf-8"))]
        )


def test_hooks_canary_ext_staged_syntax_validators(tmp_path: Path) -> None:
    hcv._validate_ext_staged_syntax("logo.png", b"\x89PNG\x00\xff")
    hcv._validate_ext_staged_syntax("cfg.json", b'{"ok": true}')
    hcv._validate_ext_staged_syntax("cfg.toml", b"[a]\nk = 1\n")
    hcv._validate_ext_staged_syntax("app.py", b"x = 1\n")
    hcv._validate_ext_staged_syntax("cfg.ini", b"[sec]\nk = v\n")
    hcv._validate_ext_staged_syntax("cfg.yml", b"a: 1\n")
    hcv._validate_ext_staged_syntax(".env.example", b"# cmt\nexport FOO=bar\n")
    hcv._validate_ext_staged_syntax("Dockerfile", b"FROM python:3.12\n")
    hcv._validate_ext_staged_syntax("schema.prisma", b"model User {\n  id Int // cmt\n}\n")

    for rel, raw in (
        ("bad_utf.py", b"\xff\xfe"),
        ("fffd.py", "x = '\ufffd'".encode("utf-8")),
        ("bad.py", b"def f(:\n"),
        ("bad.yml", b"\tindented: 1\n"),
        (".env", b"BAD LINE NO EQ\n"),
        ("Dockerfile", b"RUN echo hi\n"),
        ("bad.prisma", b"model X { \n"),
    ):
        with pytest.raises(TwoPhaseCommitError):
            hcv._validate_ext_staged_syntax(rel, raw)

    f_on_disk = tmp_path / "entry.py"
    f_on_disk.write_bytes(b"ok = 1\n")
    assert hcv._extract_ext_staged_entry(("entry.py", f_on_disk)) == ("entry.py", b"ok = 1\n")
    assert hcv._extract_ext_staged_entry((f_on_disk,)) == ("entry.py", b"ok = 1\n")
    with pytest.raises(TwoPhaseCommitError):
        hcv._extract_ext_staged_entry(())
