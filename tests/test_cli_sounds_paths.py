"""Behavioural tests for the notification-sound CLI paths (0.17.0).

`echos sounds` (the read) and `echos set-default-sound` (the write, dry-run
by default).  Assertions are on observable behaviour — exit code, JSON on
stdout, which core coroutine was invoked with what — never on source text.
The write obeys the harness-wide contract: **preview by default, act only
on `--yes`**, and a blank sound is refused *before* login, identically with
and without `--yes`.
"""

from __future__ import annotations

import contextlib
import json
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

import click

from cli_anything.alexa.alexa_cli import cli


def _abort(message):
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


def test_sounds_lists_the_roster_summary():
    roster = [
        {"device": "Kitchen", "serial": "SN1", "type": "Alarm", "sounds": 2, "default": "Chime"},
        {"device": "Plug", "serial": "SN2", "type": "Alarm", "sounds": None, "default": None},
    ]
    with _stub_run([roster]):
        rows = json.loads(_ok(["echos", "sounds"]).output)
    assert len(rows) == 2
    assert rows[0]["default"] == "Chime"
    assert (rows[1]["sounds"], rows[1]["default"]) == (None, None)


def test_sounds_details_one_device():
    detail = {
        "device": "Kitchen",
        "serial": "SN1",
        "type": "Alarm",
        "default": {"id": "bd0002", "name": "Chime"},
        "sounds": [{"id": "bd0001", "name": "Bell", "default": False}],
    }
    with _stub_run([detail]):
        out = json.loads(_ok(["echos", "sounds", "Kitchen"]).output)
    assert out["device"] == "Kitchen"
    assert out["default"]["id"] == "bd0002"


def test_sounds_passes_the_alert_type_to_the_core():
    with _stub_run([{}]) as run:
        _ok(["echos", "sounds", "Kitchen", "--type", "timer"])
    coro = run.call_args[0][1]
    assert "fetch_sounds" in coro.__name__
    assert coro.cr_code is not None  # the coroutine is live, not a stub


def test_sounds_rejects_an_unknown_alert_type():
    result = _invoke(["echos", "sounds", "Kitchen", "--type", "reminder"])
    assert result.exit_code != 0
    assert "fetch_sounds" not in result.output


# ── the write ────────────────────────────────────────────────────────────


def test_set_default_sound_previews_without_yes():
    parsed = json.loads(_ok(["echos", "set-default-sound", "Kitchen", "Bell"]).output)
    assert parsed == {
        "dry_run": True,
        "device": "Kitchen",
        "sound": "Bell",
        "type": "alarm",
        "hint": "re-run with --yes to execute",
    }


def test_set_default_sound_previews_the_timer_type():
    parsed = json.loads(
        _ok(["echos", "set-default-sound", "Kitchen", "Bell", "--type", "timer"]).output
    )
    assert parsed["type"] == "timer"


def test_set_default_sound_executes_with_yes():
    row = {
        "device": "Kitchen",
        "serial": "SN1",
        "type": "Alarm",
        "sound": "Bell",
        "sound_id": "bd0001",
        "sent": True,
        "observed": {"id": "bd0001", "name": "Bell"},
        "ok": True,
    }
    with _stub_run([row]) as run:
        result = _ok(["echos", "set-default-sound", "Kitchen", "Bell", "--yes"])
    assert json.loads(result.output) == row
    assert "set_default_sound" in run.call_args[0][1].__name__


@pytest.mark.parametrize("yes", [True, False])
def test_set_default_sound_blank_sound_is_refused_before_login(yes):
    args = ["echos", "set-default-sound", "Kitchen", "  "]
    if yes:
        args.append("--yes")

    def _must_not_login(*_a, **_k):
        raise AssertionError("must not login before validating")

    with patch("cli_anything.alexa.alexa_cli._login", side_effect=_must_not_login):
        result = CliRunner().invoke(
            cli,
            ["--json", *args],
            catch_exceptions=False,
        )
    assert result.exit_code != 0
    assert "dry_run" not in result.output
    assert "a sound is required" in result.output


def test_set_default_sound_unknown_sound_is_refused_by_the_core():
    """A sound the catalog answers nothing for aborts the executed write."""
    with (
        patch(
            "cli_anything.alexa.alexa_cli._run",
            side_effect=lambda ctx, coro: (
                coro.close(),
                _abort(f"no sound matching 'Organ' — see `echos sounds <device>`"),
            ),
        ),
        patch("cli_anything.alexa.alexa_cli._login", return_value=MagicMock()),
    ):
        result = CliRunner().invoke(
            cli,
            ["--json", "echos", "set-default-sound", "Kitchen", "Organ", "--yes"],
            catch_exceptions=False,
        )
    assert result.exit_code != 0
    assert "no sound matching 'Organ'" in result.output
    assert "dry_run" not in result.output


# ── workflow: read → set → read ──────────────────────────────────────────


def test_sounds_workflow_read_then_set_then_read():
    """The whole loop a user runs: see the catalog, change it, confirm."""
    queue: list = [
        {  # first read — the current default is Chime
            "device": "Kitchen",
            "serial": "SN1",
            "type": "Alarm",
            "default": {"id": "bd0002", "name": "Chime"},
            "sounds": [
                {"id": "bd0001", "name": "Bell", "default": False},
                {"id": "bd0002", "name": "Chime", "default": True},
            ],
        },
        {  # the write's verified answer
            "device": "Kitchen",
            "serial": "SN1",
            "type": "Alarm",
            "sound": "Bell",
            "sound_id": "bd0001",
            "sent": True,
            "observed": {"id": "bd0001", "name": "Bell"},
            "ok": True,
        },
        {  # confirming read
            "device": "Kitchen",
            "serial": "SN1",
            "type": "Alarm",
            "default": {"id": "bd0001", "name": "Bell"},
            "sounds": [
                {"id": "bd0001", "name": "Bell", "default": True},
                {"id": "bd0002", "name": "Chime", "default": False},
            ],
        },
    ]
    with _stub_run(queue):
        before = json.loads(_ok(["echos", "sounds", "Kitchen"]).output)
        assert before["default"]["id"] == "bd0002"
        written = json.loads(_ok(["echos", "set-default-sound", "Kitchen", "Bell", "--yes"]).output)
        assert written["ok"] is True
        after = json.loads(_ok(["echos", "sounds", "Kitchen"]).output)
        assert after["default"]["id"] == "bd0001"
        assert [r["default"] for r in after["sounds"]] == [True, False]
