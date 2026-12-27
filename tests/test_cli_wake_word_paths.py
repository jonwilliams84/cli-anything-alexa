"""Behavioural tests for the wake-word CLI paths (0.20.0).

`echos wake-word-catalog` (the read) and `echos set-wake-word` (the write,
dry-run by default).  Assertions are on observable behaviour — exit code,
JSON on stdout, which core coroutine was invoked with what — never on source
text.  The write obeys the harness-wide contract: **preview by default, act
only on `--yes`**, and a blank word is refused *before* login, identically
with and without `--yes`.
"""

from __future__ import annotations

import contextlib
import json
from unittest.mock import MagicMock, patch

import pytest
import click
from click.testing import CliRunner

from cli_anything.alexa.alexa_cli import cli


def _raise(message):
    raise click.ClickException(message)


def _invoke(args, obj=None):
    with patch("cli_anything.alexa.alexa_cli._login", return_value=MagicMock()):
        result = CliRunner().invoke(cli, ["--json", *args], obj=obj or {}, catch_exceptions=False)
    return result


def _ok(args):
    result = _invoke(args)
    assert result.exit_code == 0, result.output
    return result


@contextlib.contextmanager
def _stub_run(queue=None):
    """Patch ``_run``: closes the coroutine it is handed, pops the queue."""
    values = queue or []

    def fake_run(_ctx, coro):
        if hasattr(coro, "close"):
            coro.close()
        return values.pop(0) if values else {}

    with patch("cli_anything.alexa.alexa_cli._run", side_effect=fake_run) as mock_run:
        yield mock_run


# ── the read ─────────────────────────────────────────────────────────────


def test_wake_word_catalog_lists_the_roster_summary():
    rows = [
        {"device": "Kitchen", "serial": "SN1", "words": 4, "wakeWord": "alexa"},
        {"device": "Plug", "serial": "SN2", "words": None, "wakeWord": "echo"},
    ]
    with _stub_run([rows]) as run:
        result = _ok(["echos", "wake-word-catalog"])
    assert json.loads(result.output) == rows
    assert "fetch_wake_word_catalog" in run.call_args[0][1].__name__


def test_wake_word_catalog_details_one_device():
    detail = {
        "device": "Kitchen",
        "serial": "SN1",
        "deviceType": "DT1",
        "wakeWord": "alexa",
        "words": [{"device": "Kitchen", "serial": "SN1", "wakeWord": "ALEXA", "current": True}],
    }
    with _stub_run([detail]) as run:
        result = _ok(["echos", "wake-word-catalog", "Kitchen"])
    assert json.loads(result.output) == detail
    assert "fetch_wake_word_catalog" in run.call_args[0][1].__name__
    run.call_args[0][1].close()


def test_wake_word_catalog_refuses_an_unknown_device():
    with (
        patch(
            "cli_anything.alexa.alexa_cli._run",
            side_effect=lambda ctx, coro: (
                coro.close(),
                click.exceptions.Abort(),
            ),
        ),
        patch("cli_anything.alexa.alexa_cli._login", return_value=MagicMock()),
        patch("sys.exit", side_effect=SystemExit(1)),
    ):
        result = CliRunner().invoke(
            cli,
            ["--json", "echos", "wake-word-catalog", "Garage"],
            obj={},
            catch_exceptions=True,
        )
    assert result.exit_code != 0


# ── the write ────────────────────────────────────────────────────────────


def test_set_wake_word_previews_without_yes():
    parsed = json.loads(_ok(["echos", "set-wake-word", "Kitchen", "computer"]).output)
    assert parsed == {
        "dry_run": True,
        "device": "Kitchen",
        "wakeWord": "COMPUTER",
        "hint": "re-run with --yes to execute",
    }


def test_set_wake_word_preview_is_space_tolerant():
    parsed = json.loads(_ok(["echos", "set-wake-word", "Kitchen", "  alexa "]).output)
    assert parsed["wakeWord"] == "ALEXA"


def test_set_wake_word_executes_with_yes():
    row = {
        "device": "Kitchen",
        "serial": "SN1",
        "wakeWord": "COMPUTER",
        "sent": True,
        "observed": "alexa",
        "ok": False,
    }
    with _stub_run([row]) as run:
        result = _ok(["echos", "set-wake-word", "Kitchen", "computer", "--yes"])
    assert json.loads(result.output) == row
    assert "set_wake_word" in run.call_args[0][1].__name__


@pytest.mark.parametrize("yes", [True, False])
def test_set_wake_word_blank_word_is_refused_before_login(yes):
    args = ["echos", "set-wake-word", "Kitchen", "   "]
    if yes:
        args.append("--yes")

    def _must_not_login(*_a, **_k):
        raise AssertionError("must not login before validating")

    with patch("cli_anything.alexa.alexa_cli._login", side_effect=_must_not_login):
        result = CliRunner().invoke(cli, ["--json", *args], catch_exceptions=False)
    assert result.exit_code != 0
    assert "dry_run" not in result.output
    assert "a wake word is required" in result.output


def test_set_wake_word_unknown_word_is_refused_by_the_core():
    """A word the device's locale does not support aborts the executed write."""
    with (
        patch(
            "cli_anything.alexa.alexa_cli._run",
            side_effect=lambda ctx, coro: (
                coro.close(),
                _raise("wake word 'HEY' is not supported by this device — supported: ALEXA, ECHO"),
            ),
        ),
        patch("cli_anything.alexa.alexa_cli._login", return_value=MagicMock()),
    ):
        result = CliRunner().invoke(
            cli,
            ["--json", "echos", "set-wake-word", "Kitchen", "Hey", "--yes"],
            catch_exceptions=False,
        )
    assert result.exit_code != 0
    assert "not supported by this device" in result.output
    assert "dry_run" not in result.output


# ── workflow: catalog → set → confirm ────────────────────────────────────


def test_wake_word_workflow_catalog_then_set_then_confirm():
    """The whole loop a user runs: see the words, change it, confirm."""
    queue: list = [
        {  # the catalog read
            "device": "Kitchen",
            "serial": "SN1",
            "deviceType": "DT1",
            "wakeWord": "alexa",
            "words": [
                {"device": "Kitchen", "serial": "SN1", "wakeWord": "ALEXA", "current": True},
                {"device": "Kitchen", "serial": "SN1", "wakeWord": "COMPUTER", "current": False},
            ],
        },
        {  # the write's verified answer
            "device": "Kitchen",
            "serial": "SN1",
            "wakeWord": "COMPUTER",
            "sent": True,
            "observed": "computer",
            "ok": True,
        },
        {  # the confirmation read
            "device": "Kitchen",
            "serial": "SN1",
            "wakeWord": "computer",
        },
    ]
    with _stub_run(queue) as run:
        catalog = json.loads(_ok(["echos", "wake-word-catalog", "Kitchen"]).output)
        assert [w["wakeWord"] for w in catalog["words"]] == ["ALEXA", "COMPUTER"]
        written = json.loads(_ok(["echos", "set-wake-word", "Kitchen", "Computer", "--yes"]).output)
        assert written["ok"] is True
        confirmed = json.loads(_ok(["echos", "wake-word", "Kitchen"]).output)
        assert confirmed["wakeWord"] == "computer"
    assert len(run.call_args_list) == 3
